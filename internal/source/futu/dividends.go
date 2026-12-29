package futu

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

var dividendSymbol = regexp.MustCompile(`^(HK\.[0-9]{5}|S[HZ]\.[0-9]{6})$`)

type Dividend struct {
	Year      string      `json:"fiscal_year"`
	Statement string      `json:"statement"`
	Process   string      `json:"process"`
	Currency  string      `json:"currency"`
	Amount    json.Number `json:"dividend_per_share"`
	Ex        string      `json:"ex_date"`
	Record    string      `json:"record_date"`
	Paid      string      `json:"dividend_payable_date"`
	Published string      `json:"pub_date"`
}

func decodeDividendPage(raw []byte) ([]Dividend, bool, error) {
	var d struct {
		Code *int `json:"ret_code"`
		Data struct {
			Items []Dividend `json:"dividend_list"`
		}
		Pagination struct {
			Limit *bool `json:"limit_reached"`
			More  *bool `json:"has_more"`
		}
	}
	if json.Unmarshal(raw, &d) != nil || d.Code == nil || *d.Code != 0 || d.Data.Items == nil || d.Pagination.Limit == nil || len(d.Data.Items) > 100 ||
		*d.Pagination.Limit != (len(d.Data.Items) == 100) || (!*d.Pagination.Limit && (d.Pagination.More == nil || *d.Pagination.More)) {
		return nil, false, errors.New("invalid or incomplete dividend response")
	}
	for i := range d.Data.Items {
		a := &d.Data.Items[i]
		if a.Process == "" || a.Statement == "" || a.Amount == "" {
			return nil, false, errors.New("missing dividend terms")
		}
		for _, s := range []*string{&a.Ex, &a.Paid, &a.Record, &a.Published} {
			if *s == "" || *s == "--" {
				*s = ""
				continue
			}
			t, err := time.Parse("2006/01/02", *s)
			if err != nil {
				return nil, false, err
			}
			*s = t.Format(time.DateOnly)
		}
	}
	return d.Data.Items, *d.Pagination.Limit, nil
}

type DividendPage struct {
	Page
	Route string
	Items []Dividend
}

// A full response has no cursor. Split on payable dates and preserve undated
// records only from the unfiltered page. Never combine overlapping paid rows.
func DividendHistory(symbol string, read func(string) (Page, []byte, error)) ([]DividendPage, error) {
	if !dividendSymbol.MatchString(symbol) {
		return nil, errors.New("invalid dividend symbol")
	}
	var pages []DividendPage
	var visit func(string, string) error
	visit = func(lo, hi string) error {
		route := symbol + "/corporate-actions/dividends"
		var params []string
		if lo != "" {
			params = append(params, "min_payable_date="+lo)
		}
		if hi != "" {
			params = append(params, "max_payable_date="+hi)
		}
		if len(params) > 0 {
			route += "?" + strings.Join(params, "&")
		}
		p, raw, err := read(route)
		if err != nil {
			return err
		}
		if p.Code != symbol || p.Kind != "dividends" || p.RequestSHA256 != digest([]byte(route)) || p.Retrieved.IsZero() {
			return errors.New("dividend request mismatch")
		}
		items, full, err := decodeDividendPage(raw)
		if err != nil {
			return err
		}
		var dates []string
		for _, item := range items {
			if item.Paid == "" && len(params) == 0 {
				continue
			}
			if item.Paid == "" || item.Paid < lo || hi != "" && item.Paid >= hi {
				return errors.New("payable date outside dividend window")
			}
			dates = append(dates, item.Paid)
		}
		if !full {
			pages = append(pages, DividendPage{p, route, items})
			return nil
		}
		sort.Strings(dates)
		if len(dates) < 2 || dates[0] == dates[len(dates)-1] {
			return errors.New("dividend window still truncated")
		}
		mid := dates[len(dates)/2]
		if mid == dates[0] {
			mid = dates[len(dates)-1]
		}
		start := len(pages)
		pages = append(pages, DividendPage{p, route, items})
		if err = visit(lo, mid); err != nil {
			return err
		}
		if err = visit(mid, hi); err != nil {
			return err
		}
		found := map[Dividend]int{}
		for _, part := range pages[start+1:] {
			for _, v := range part.Items {
				found[v]++
			}
		}
		for i, v := range items {
			if v.Paid == "" {
				continue
			}
			found[v]--
			if found[v] < 0 {
				return errors.New("dividend windows disagree with unfiltered response")
			}
			items[i] = Dividend{}
		}
		return nil
	}
	if err := visit("", ""); err != nil {
		return nil, fmt.Errorf("%s: %w", symbol, err)
	}
	return pages, nil
}

// Keep one resumable receipt for each local day. Check the archived body before use.
func AcquireDividends(ctx context.Context, root string, symbols []string, log io.Writer) (map[string][]DividendPage, error) {
	dir := filepath.Join(root, "derived", "dividends")
	for _, d := range []string{dir, filepath.Join(root, "futu")} {
		if err := os.MkdirAll(d, 0700); err != nil {
			return nil, err
		}
	}
	day := time.Now().UTC().Add(8 * time.Hour).Format(time.DateOnly)
	file := filepath.Join(dir, day+".json")
	seen := map[string]Page{}
	if data, err := os.ReadFile(file); err == nil {
		if json.Unmarshal(data, &seen) != nil || seen == nil {
			return nil, errors.New("invalid dividends receipt")
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	tick := time.NewTicker(700 * time.Millisecond)
	defer tick.Stop()
	pages := map[string][]DividendPage{}
	for n, symbol := range symbols {
		history, err := DividendHistory(symbol, func(route string) (Page, []byte, error) {
			key := symbol + strings.TrimPrefix(route, symbol+"/corporate-actions/dividends")
			p, ok := seen[key]
			var raw []byte
			var err error
			if ok {
				if p.Retrieved.UTC().Add(8*time.Hour).Format(time.DateOnly) != day {
					return Page{}, nil, errors.New("invalid receipt date")
				}
				raw, err = p.Read(root)
				return p, raw, err
			}
			select {
			case <-ctx.Done():
				return Page{}, nil, ctx.Err()
			case <-tick.C:
			}
			p, raw, err = fetchPage(ctx, root, symbol, "dividends", route)
			if err != nil {
				return Page{}, nil, err
			}
			if _, _, err = decodeDividendPage(raw); err != nil {
				return Page{}, nil, err
			}
			seen[key] = p
			b, err := json.Marshal(seen)
			if err == nil {
				err = writeFile(file, b)
			}
			return p, raw, err
		})
		if err != nil {
			return nil, err
		}
		pages[symbol] = history
		if (n+1)%25 == 0 {
			fmt.Fprintf(log, "dividends %d/%d\n", n+1, len(symbols))
		}
	}
	return pages, nil
}
