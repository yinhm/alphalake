package portfolio

import (
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"strconv"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
)

type Snapshot struct {
	Days    []Day
	Pairs   map[string]string // HK code → mainland symbol
	Indices map[string][]domain.DailyBar
}

type Read func(source, dataset, url, mediaType string, historical bool) ([]byte, error)

func Load(through time.Time, read Read) (Snapshot, error) {
	var s Snapshot
	end := through.Format(time.DateOnly)
	for y := 2016; y <= through.Year(); y++ {
		suffix, media := "-Calendar_csv_e.csv", "text/csv"
		if _, ok := early[y]; ok {
			suffix, media = "-Calendar.pdf", "application/pdf"
		}
		raw, err := read("hkex", "stock_connect_calendar", calendarBase+strconv.Itoa(y)+suffix, media, y < through.Year())
		if err != nil {
			return s, err
		}
		days, err := calendar(y, raw)
		if err != nil {
			return s, err
		}
		s.Days = append(s.Days, days...)
	}
	s.Indices = make(map[string][]domain.DailyBar)
	for _, symbol := range []string{"sh000300", "hkHSI"} {
		var bars []domain.DailyBar
		var expected []string
		for _, d := range s.Days {
			if d.Date <= end && (symbol == "hkHSI" && d.HK > 0 || symbol == "sh000300" && d.CN > 0) {
				expected = append(expected, d.Date)
			}
		}
		for y := 2016; len(expected) > 0 && fmt.Sprintf("%d-01-01", y) <= expected[len(expected)-1]; y += 2 {
			// A two-year window fits the endpoint's 640-day limit without truncation.
			until := min(fmt.Sprintf("%d-12-31", y+1), end)
			url := fmt.Sprintf("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%d-01-01,%s,640,", symbol, y, until)
			raw, err := read("tencent", "benchmark_daily", url, "application/json", y+1 < through.Year())
			if err != nil {
				return s, err
			}
			part, err := quotes(symbol, y, until, raw)
			if err != nil {
				return s, err
			}
			bars = append(bars, part...)
		}
		if len(expected) == 0 || len(expected) != len(bars) {
			return s, fmt.Errorf("%s expected %d trading days, got %d", symbol, len(expected), len(bars))
		}
		for i, date := range expected {
			if bars[i].TradeDate.Format(time.DateOnly) != date {
				return s, fmt.Errorf("%s calendar mismatch at %s", symbol, date)
			}
		}
		s.Indices[symbol] = bars
	}
	var err error
	s.Pairs, err = pairs(read)
	return s, err
}

func quotes(symbol string, year int, until string, raw []byte) ([]domain.DailyBar, error) {
	var result struct {
		Code *int
		Data map[string]struct {
			Day [][]string
			QT  map[string]json.RawMessage
		}
	}
	if err := json.Unmarshal(raw, &result); err != nil {
		return nil, fmt.Errorf("%s: %w", symbol, err)
	}
	data := result.Data[symbol]
	var qt []json.RawMessage
	if err := json.Unmarshal(data.QT[symbol], &qt); err != nil {
		return nil, err
	}
	if result.Code == nil || *result.Code != 0 || len(qt) < 3 || string(qt[2]) != strconv.Quote(symbol[2:]) || len(data.Day) == 0 {
		return nil, fmt.Errorf("invalid %s response for %d", symbol, year)
	}
	var bars []domain.DailyBar
	var last time.Time
	for _, row := range data.Day {
		if len(row) != 6 {
			return nil, fmt.Errorf("unexpected %s row for %d", symbol, year)
		}
		day, err := time.Parse(time.DateOnly, row[0])
		if err != nil || day.Year() < year || row[0] > until || !day.After(last) {
			return nil, fmt.Errorf("invalid %s date %s", symbol, row[0])
		}
		last = day
		b := domain.DailyBar{Source: "tencent", TradeDate: day}
		var activity float64
		for i, target := range []*float64{&b.Open, &b.Close, &b.High, &b.Low, &activity} {
			v, err := strconv.ParseFloat(row[i+1], 64)
			if err != nil || math.IsNaN(v) || math.IsInf(v, 0) || v < 0 {
				return nil, fmt.Errorf("invalid %s number at %s", symbol, row[0])
			}
			*target = v
		}
		if b.Low <= 0 || b.Low > min(b.Open, b.Close) || b.High < max(b.Open, b.Close) {
			return nil, fmt.Errorf("invalid %s OHLC at %s", symbol, row[0])
		}
		if activity == 0 {
			// Tencent repeats the previous close on these two HKEX weather closures.
			if symbol == "hkHSI" && (row[0] == "2020-10-13" || row[0] == "2023-07-17") && len(bars) > 0 && b.Low == b.High && b.Close == bars[len(bars)-1].Close {
				continue
			}
			return nil, fmt.Errorf("unexpected %s inactive row at %s", symbol, row[0])
		}
		bars = append(bars, b)
	}
	return bars, nil
}

var hkCode = regexp.MustCompile("^[0-9]{5}$")
var cnCode = regexp.MustCompile("^[036][0-9]{5}$")

func pairs(read Read) (map[string]string, error) {
	links := map[string]string{}
	seen := map[string]bool{}
	total, last := 0, ""
	for page := 1; ; page++ {
		url := fmt.Sprintf("https://82.push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=0&np=1&fltt=2&invt=2&fid=f12&fs=b:MK0101&fields=f12,f13,f14,f191,f192,f193", page)
		raw, err := read("eastmoney", "ah_pairs", url, "application/json", false)
		if err != nil {
			return nil, err
		}
		var reply struct {
			RC   *int
			Data struct {
				Total int
				Diff  []struct {
					F12, F191 string
					F13, F192 *int
				}
			}
		}
		if err = json.Unmarshal(raw, &reply); err != nil {
			return nil, err
		}
		if page == 1 {
			total = reply.Data.Total
		}
		if reply.RC == nil || *reply.RC != 0 || total <= 0 || total > 10000 || reply.Data.Total != total || len(reply.Data.Diff) != min(100, total-len(links)) {
			return nil, fmt.Errorf("invalid Eastmoney A/H page %d", page)
		}
		for _, x := range reply.Data.Diff {
			h, a := x.F12, x.F191
			if !hkCode.MatchString(h) || !cnCode.MatchString(a) || x.F13 == nil || *x.F13 != 116 || x.F192 == nil || *x.F192 < 0 || *x.F192 > 1 || (*x.F192 == 1) != (a[0] == '6') || h <= last || seen[a] {
				return nil, fmt.Errorf("invalid or duplicate A/H pair %q/%q", a, h)
			}
			last = h
			seen[a] = true
			links[h] = []string{"sz", "sh"}[*x.F192] + a
		}
		if len(links) == total {
			return links, nil
		}
	}
}
