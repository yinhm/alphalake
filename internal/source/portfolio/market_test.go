package portfolio

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

func TestPortfolioCalendar(t *testing.T) {
	var csv strings.Builder
	csv.WriteString("Date,Day of Week,Hong Kong,Shanghai & Shenzhen,Northbound Trading,Southbound Trading\r\n")
	for d := time.Date(2024, 1, 1, 0, 0, 0, 0, time.UTC); d.Year() == 2024; d = d.AddDate(0, 0, 1) {
		if d.Weekday() == 0 || d.Weekday() == 6 {
			continue
		}
		flags := ",,,"
		switch d.Format("0102") {
		case "0101":
			flags = "Holiday,Holiday,Closed,Closed"
		case "0209":
			flags = "Half Day,Non-trading Day^,Closed,Closed"
		case "1224":
			flags = "Half Day,,Closed,Half Day"
		}
		fmt.Fprintf(&csv, "%s,%s,%s\r\n", d.Format(time.DateOnly), d.Format("Mon"), flags)
	}
	body := csv.String()
	days, err := calendar(2024, []byte(body))
	if err != nil || len(days) != 366 {
		t.Fatal(len(days), err)
	}
	for _, w := range []Day{{"2024-01-01", 0, 0, 0}, {"2024-01-06", 0, 0, 0}, {"2024-02-09", 0, 12, 0}, {"2024-09-06", 15, 0, 0}, {"2024-12-24", 15, 12, 12}, {"2024-12-31", 15, 16, 16}} {
		d, _ := time.Parse(time.DateOnly, w.Date)
		if got := days[d.YearDay()-1]; got != w {
			t.Fatal(got, w)
		}
	}
	for _, bad := range []string{strings.Replace(body, "2024-01-02", "2024-01-03", 1), strings.Replace(body, "Closed,Closed", "Closed,", 1), strings.Replace(body, "Half Day", "Unknown", 1)} {
		if _, err = calendar(2024, []byte(bad)); err == nil {
			t.Fatal("unverified day accepted")
		}
	}
	if _, err = calendar(2018, []byte("unreviewed PDF")); err == nil {
		t.Fatal("accepted changed PDF")
	}
}

func TestBenchmarkAndIssuerPairs(t *testing.T) {
	const response = `{"code":0,"data":{"hkHSI":{"qt":{"hkHSI":["100","恒生指数","HSI"]},"day":[["2023-07-14","19200","19413.78","19500","19100","123"],["2023-07-17","19413.78","19413.78","19413.78","19413.78","0"]]}}}`
	parse := func(body string) error {
		bars, err := quotes("hkHSI", 2022, "2023-12-31", []byte(body))
		if err == nil && (len(bars) != 1 || bars[0].High != 19500 || bars[0].Low != 19100 || bars[0].Close != 19413.78) {
			t.Fatal(bars)
		}
		return err
	}
	if err := parse(response); err != nil {
		t.Fatal(err)
	}
	for _, s := range []string{strings.Replace(response, "19500", "19000", 1), strings.Replace(response, "19413.78", "19300", 1), strings.Replace(response, "2023-07-17", "2023-07-18", 1), strings.Replace(response, `"HSI"`, `"ABC"`, 1)} {
		if parse(s) == nil {
			t.Fatal("invalid session accepted")
		}
	}
	const links = `{"rc":0,"data":{"total":2,"diff":[{"f12":"00168","f13":116,"f191":"600600","f192":1},{"f12":"00300","f13":116,"f191":"000333","f192":0}]}}`
	read := func(body string) Read {
		return func(string, string, string, string, bool) ([]byte, error) { return []byte(body), nil }
	}
	m, err := pairs(read(links))
	if err != nil || m["00168"] != "sh600600" || m["00300"] != "sz000333" {
		t.Fatal(m, err)
	}
	for _, s := range []string{strings.Replace(links, "00300", "00168", 1), strings.Replace(links, "000333", "600600", 1), strings.Replace(links, `"total":2`, `"total":3`, 1), strings.Replace(links, `"f192":0`, `"f192":1`, 1)} {
		if _, err = pairs(read(s)); err == nil {
			t.Fatal("accepted bad link")
		}
	}
}

func TestPortfolioReturnLevel(t *testing.T) {
	date := time.Date(2026, 12, 30, 0, 0, 0, 0, time.UTC)
	row := "20261230\tHang Seng Index (Gross Total Return Index)\tHKD\t83859.29\n"
	for _, sample := range []string{row, row + row, strings.Replace(row, "HKD", "USD", 1), strings.Replace(row, "30", "29", 1)} {
		b := []byte{255, 254}
		for _, ch := range "header\nheader\n" + sample {
			b = append(b, byte(ch), 0)
		}
		v, e := hsiClose(b, date)
		if (sample == row) != (e == nil && v == 83859.29) {
			t.Fatal(v, e)
		}
	}
}
