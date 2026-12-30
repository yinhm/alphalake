package portfolio

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"golang.org/x/text/encoding/unicode"
)

const hsiBase = "https://www.hsi.com.hk/api/wsit-hsi-ddoc-ea-public-website-proxy/v1/"

// ReturnLevels consumes the official close only. The exchange calendar, not
// duplicated boundary observations from the CSI API, determines sessions.
func ReturnLevels(start, end time.Time, read Read) (map[string][]domain.DailyBar, error) {
	result := map[string][]domain.DailyBar{}
	for y := start.Year(); y <= end.Year(); y++ {
		first, last := max(start.Format("20060102"), fmt.Sprintf("%d0101", y)), min(end.Format("20060102"), fmt.Sprintf("%d1231", y))
		raw, err := read("csindex", "benchmark_daily", "https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode=H00300&startDate="+first+"&endDate="+last, "application/json", false)
		if err != nil {
			return nil, err
		}
		var data struct {
			Code string
			Data []struct {
				TradeDate, IndexCode string
				Close                float64
			}
		}
		if json.Unmarshal(raw, &data) != nil || data.Code != "200" || len(data.Data) == 0 {
			return nil, fmt.Errorf("invalid CSI response %d", y)
		}
		for _, r := range data.Data {
			d, e := time.Parse("20060102", r.TradeDate)
			if e != nil || r.IndexCode != "H00300" || r.Close <= 0 || r.TradeDate < first || r.TradeDate > last {
				return nil, fmt.Errorf("invalid H00300 %s", r.TradeDate)
			}
			result["H00300"] = append(result["H00300"], domain.DailyBar{Source: "csindex", TradeDate: d, Close: r.Close})
		}
	}
	raw, err := read("hsi", "benchmark_daily", hsiBase+"product-data/pub/series/metadata/v2?data=dailyReport&seriesCode=hstri", "application/json", false)
	if err != nil {
		return nil, err
	}
	var meta []struct {
		ReportList []struct {
			ReportType string
			ReportDate []struct{ Date, URL string }
		}
	}
	if json.Unmarshal(raw, &meta) != nil || len(meta) == 0 {
		return nil, fmt.Errorf("invalid HSI catalogue")
	}
	for _, r := range meta[0].ReportList {
		if r.ReportType != "idx" {
			continue
		}
		for _, f := range r.ReportDate {
			d, e := time.Parse(time.DateOnly, f.Date)
			if e != nil || !strings.HasPrefix(f.URL, "/public-website/webapp/contents/en/indexes/report/hstri/idx_") {
				return nil, fmt.Errorf("invalid HSI file %s", f.Date)
			}
			if d.Before(start) || d.After(end) {
				continue
			}
			b, e := read("hsi", "benchmark_daily", hsiBase+"content/gcs/download?resource="+url.QueryEscape(f.URL), "text/csv", d.Before(end))
			if e != nil {
				return nil, e
			}
			value, e := hsiClose(b, d)
			if e != nil {
				return nil, e
			}
			if value > 0 {
				result["HSIGTR"] = append(result["HSIGTR"], domain.DailyBar{Source: "hsi", TradeDate: d, Close: value})
			}
		}
	}
	return result, nil
}

func hsiClose(b []byte, day time.Time) (float64, error) {
	text, err := unicode.UTF16(unicode.LittleEndian, unicode.ExpectBOM).NewDecoder().Bytes(b)
	if err != nil {
		return 0, err
	}
	reader := csv.NewReader(bytes.NewReader(text))
	reader.Comma = '\t'
	reader.FieldsPerRecord = -1
	rows, err := reader.ReadAll()
	if err != nil || len(rows) < 3 {
		return 0, fmt.Errorf("invalid HSI daily file %s", day)
	}
	var value float64
	for _, r := range rows {
		if len(r) < 4 || !strings.HasPrefix(r[1], "Hang Seng Index (Gross Total Return Index)") {
			continue
		}
		v, e := strconv.ParseFloat(r[3], 64)
		if value != 0 || e != nil || !(v > 0 && v < 1e10) || r[0] != day.Format("20060102") || r[2] != "HKD" {
			return 0, fmt.Errorf("invalid HSI level %s", day)
		}
		value = v
	}
	return value, nil
}
