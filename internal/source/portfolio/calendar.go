// Package portfolio reads public market reference data for the tracked universe.
package portfolio

import (
	"bytes"
	"crypto/sha256"
	"encoding/csv"
	"fmt"
	"slices"
	"strings"
	"time"
)

const calendarBase = "https://www.hkex.com.hk/-/media/HKEX-Market/Mutual-Market/Stock-Connect/Reference-Materials/Trading-Hour,-Trading-and-Settlement-Calendar/"

// Local scheduled close hour, zero on closed days. South is the channel, not another MIC.
type Day struct {
	Date          string
	CN, HK, South int
}

// The early PDFs do not have a machine-readable date column. Reviewed weekdays
// include the SSE year-end notices, which supersede provisional Connect schedules.
var early = map[int]struct{ digest, cn, hk, half, southExtra string }{
	2016: {"5957280ec4c7912bbc63e7bc671044100ec15d4f48c16a8ab560c3c087fcba90",
		"0101 0208 0209 0210 0211 0212 0404 0502 0609 0610 0915 0916 1003 1004 1005 1006 1007",
		"0101 0208 0209 0210 0325 0328 0404 0502 0609 0701 0916 1010 1226 1227", "",
		"0204 0205 0607 0608 0913 0914 0929 0930"},
	2017: {"bd975123c4c3db650fcda4040173e2453c60be5cd3e501cca68575cfa82100c7",
		"0102 0127 0130 0131 0201 0202 0403 0404 0501 0529 0530 1002 1003 1004 1005 1006",
		"0102 0130 0131 0404 0414 0417 0501 0503 0530 1002 1005 1225 1226", "0127",
		"0125 0126 0330 0331 0525 0526 0928 0929"},
	2018: {"4623bfc4beb0398de435a776725f115618d15257e963403e832288cabe3f9ae5",
		"0101 0215 0216 0219 0220 0221 0405 0406 0430 0501 0618 0924 1001 1002 1003 1004 1005 1231",
		"0101 0216 0219 0330 0402 0405 0501 0522 0618 0702 0925 1001 1017 1225 1226", "0215 1224 1231",
		"0213 0214 0403 0404 0426 0427 0920 0921 0927 0928 1227 1228"},
}

func calendar(year int, body []byte) ([]Day, error) {
	old, pdf := early[year]
	var rows [][]string
	if pdf {
		if fmt.Sprintf("%x", sha256.Sum256(body)) != old.digest {
			return nil, fmt.Errorf("HKEX %d PDF changed, review required", year)
		}
	} else {
		body = bytes.ReplaceAll(body, []byte("\r\n"), []byte("\n"))
		r := csv.NewReader(bytes.NewReader(bytes.ReplaceAll(body, []byte("\r"), []byte("\n"))))
		r.FieldsPerRecord = -1
		lines, err := r.ReadAll()
		if err != nil {
			return nil, err
		}
		header := []string{"Date", "Day of Week", "Hong Kong", "Shanghai & Shenzhen", "Northbound Trading", "Southbound Trading"}
		found := false
		for _, row := range lines {
			if len(row) >= 6 && slices.Equal(row[:6], header) {
				found = true
				continue
			}
			if len(row) > 0 && strings.HasPrefix(row[0], "20") {
				if !found || len(row) < 6 {
					return nil, fmt.Errorf("unexpected HKEX calendar layout at %s", row[0])
				}
				rows = append(rows, row)
			}
		}
	}
	var days []Day
	for t := time.Date(year, 1, 1, 0, 0, 0, 0, time.UTC); t.Year() == year; t = t.AddDate(0, 0, 1) {
		d := Day{Date: t.Format(time.DateOnly)}
		if t.Weekday() != time.Saturday && t.Weekday() != time.Sunday {
			if pdf {
				has := func(dates string) bool { return slices.Contains(strings.Fields(dates), t.Format("0102")) }
				if !has(old.cn) {
					d.CN = 15
				}
				if !has(old.hk) {
					d.HK = 16
				}
				if has(old.half) {
					d.HK = 12
				}
				if d.CN > 0 && !has(old.southExtra) {
					d.South = d.HK
				}
			} else {
				if len(rows) == 0 || rows[0][0] != d.Date || rows[0][1] != t.Format("Mon") {
					return nil, fmt.Errorf("missing or misplaced HKEX weekday %s", d.Date)
				}
				row := rows[0]
				rows = rows[1:]
				switch row[2] {
				case "":
					d.HK = 16
				case "Half Day":
					d.HK = 12
				case "Holiday":
				default:
					return nil, fmt.Errorf("unknown HK session %v", row)
				}
				switch row[3] {
				case "":
					d.CN = 15
				case "Holiday", "Non-trading Day^":
				default:
					return nil, fmt.Errorf("unknown mainland session %v", row)
				}
				switch row[5] {
				case "Closed":
				case "", "+", "Half Day":
					if d.HK == 0 || d.CN == 0 || row[5] == "Half Day" && d.HK != 12 {
						return nil, fmt.Errorf("inconsistent Southbound session %v", row)
					}
					d.South = d.HK
				default:
					return nil, fmt.Errorf("unknown Southbound session %v", row)
				}
			}
			// HKEX full-day weather closures after publication of the annual schedule.
			switch d.Date {
			case "2016-08-02", "2016-10-21", "2017-08-23", "2020-10-13", "2021-10-13", "2023-07-17", "2023-09-01", "2023-09-08", "2024-09-06":
				d.HK, d.South = 0, 0
			}
		}
		days = append(days, d)
	}
	if len(rows) != 0 {
		return nil, fmt.Errorf("extra HKEX days in %d", year)
	}
	return days, nil
}
