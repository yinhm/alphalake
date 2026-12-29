// Package safe parses the reviewed SAFE USD and HKD central parities.
package safe

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"regexp"
	"time"

	"github.com/yinhm/alphalake/internal/source/reference"
)

const Source = "safe"
const Dataset = "fx-cny-central-parity-v2"
const URL = "https://www.safe.gov.cn/AppStructured/hlw/RMBQuery.do"
const Script = "internal/source/safe/parse.py"
const ParserVersion = "safe-fx-v2"

type Rate struct {
	Date          string `json:"date"`
	Currency      string `json:"currency"`
	RawValue      string `json:"raw_value"`
	Value         string `json:"value"`
	SourceLocator string `json:"source_locator"`
}
type Snapshot struct {
	reference.Header
	Start        string `json:"start"`
	End          string `json:"end"`
	Observations []Rate `json:"observations"`
}

func WindowURL(start, end string) string {
	return URL + "?" + url.Values{"startDate": {start}, "endDate": {end}, "queryYN": {"true"}}.Encode()
}

func Parse(ctx context.Context, python, script, path string) (Snapshot, string, error) {
	var s Snapshot
	hash, err := reference.Parse(ctx, python, script, path, nil, &s)
	if err != nil {
		return s, "", err
	}
	return s, hash, Validate(s)
}

const maxMissingDays = 13 // 十年样本最长连续缺报 10 天，满两周需核验响应是否截断。

var amount = regexp.MustCompile(`^[0-9]+(\.[0-9]{1,8})?$`)

func Validate(s Snapshot) error {
	if err := s.Header.Validate("alphalake-safe-fx-v2", ParserVersion); err != nil {
		return err
	}
	start, e1 := time.Parse(time.DateOnly, s.Start)
	end, e2 := time.Parse(time.DateOnly, s.End)
	n := len(s.Observations)
	if e1 != nil || e2 != nil || start.Year() != end.Year() || end.Before(start) || n == 0 || n%2 != 0 || n > 2*(1+int(end.Sub(start)/(24*time.Hour))) || s.Observations[0].Date != s.ObservationDate {
		return errors.New("invalid FX scope")
	}
	previous := end.AddDate(0, 0, 1)
	for i := 0; i < n; i += 2 {
		day, err := time.Parse(time.DateOnly, s.Observations[i].Date)
		if err != nil || !day.Before(previous) || day.Before(start) {
			return errors.New("invalid FX date or ordering")
		}
		// Detect truncated annual responses. This guard does not certify individual holidays.
		if previous.Sub(day) > (maxMissingDays+1)*24*time.Hour {
			return fmt.Errorf("unverified FX gap after %s", s.Observations[i].Date)
		}
		previous = day
		for j, column := range []struct{ code, name string }{{"USD", "美元"}, {"HKD", "港元"}} {
			o := s.Observations[i+j]
			if o.Date != s.Observations[i].Date || o.Currency != column.code ||
				o.SourceLocator != "#InfoTable/date="+o.Date+"/"+column.name ||
				!amount.MatchString(o.RawValue) || o.Value <= "0.000000000000" {
				return errors.New("invalid FX pair, unit or locator")
			}
			if err := reference.Decimal12(o.RawValue, o.Value, 100); err != nil {
				return err
			}
		}
	}
	if previous.Sub(start) > maxMissingDays*24*time.Hour {
		return errors.New("unverified FX gap at start of window")
	}
	return nil
}
