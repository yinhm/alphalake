package futu

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestHKScope(t *testing.T) {
	names := func() map[string]string {
		m := map[string]string{}
		for line := range strings.Lines(selection) {
			for _, c := range strings.Fields(line)[1:] {
				m[c] = c
			}
		}
		return m
	}
	u, err := selectStocks(selection, names())
	if err != nil || len(u) != 100 {
		t.Fatal(len(u), err)
	}
	m := names()
	delete(m, u[0].Code)
	if _, e := selectStocks(selection, m); e == nil {
		t.Fatal("missing membership")
	}
	if _, e := selectStocks(strings.Replace(selection, u[0].Code, u[1].Code, 1), names()); e == nil {
		t.Fatal("duplicate member")
	}
}

func TestHKQuota(t *testing.T) {
	credentials(t)
	old := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = old })
	body := `{"ret_code":0,"data":{"pool":"standard","available":895,"used":100,"reserved":5,"total":1000,"details":[{"target_id":"secret"}]}}`
	http.DefaultTransport = roundTripFunc(func(req *http.Request) (*http.Response, error) {
		if req.URL.RequestURI() != "/api/v1.0/quote/quotas/history-kline?pool=standard&limit=1" {
			t.Fatal(req.URL)
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(body))}, nil
	})
	q, e := HistoryQuota(t.Context())
	raw, _ := json.Marshal(q)
	if e != nil || *q.Available != 895 || strings.Contains(string(raw), "secret") {
		t.Fatal(e)
	}
	if q.check(895) != nil || q.check(896) == nil {
		t.Fatal("quota guard")
	}
	body = strings.Replace(body, "895", "900", 1)
	if _, e = HistoryQuota(t.Context()); e == nil {
		t.Fatal("reserved quota ignored")
	}
}

func TestHKPageChain(t *testing.T) {
	s := Stock{Code: "00700"}
	root := t.TempDir()
	if e := os.Mkdir(filepath.Join(root, "futu"), 0700); e != nil {
		t.Fatal(e)
	}
	b := Batch{Start: Since, End: "2026-12-28", Pages: map[string][]Page{}}
	read := func(kind, path string) ([]byte, error) {
		if !strings.HasPrefix(path, "HK.00700/") {
			t.Fatal(path)
		}
		body := `"report_list":[{"fiscal_year":2025}]`
		next := `"has_more":false`
		switch kind {
		case "daily":
			if !strings.Contains(path, "autype=0") || !strings.Contains(path, "ktype=2") {
				t.Fatal(path)
			}
			body = `"kline_list":[]`
			if !strings.Contains(path, "page_token=a%2Bb") {
				next = `"has_more":true,"next_page_token":"a+b"`
			}
		case "rehab":
			body = `"rehabs":[]`
		case "income":
			if !strings.Contains(path, "next_key=a%2Fb") {
				next = `"has_more":true,"next_key":"a/b"`
			}
		}
		raw := []byte(fmt.Sprintf(`{"ret_code":0,"data":{%s},"pagination":{%s}}`, body, next))
		p := Page{s.Code, kind, digest(raw), digest([]byte(path)), time.Now(), len(raw)}
		var buf bytes.Buffer
		z := gzip.NewWriter(&buf)
		if _, err := z.Write(raw); err != nil {
			t.Fatal(err)
		}
		if err := z.Close(); err != nil {
			t.Fatal(err)
		}
		b.Pages[s.Code] = append(b.Pages[s.Code], p)
		return raw, writeFile(filepath.Join(root, p.File()), buf.Bytes())
	}
	if err := walk(s, b.Start, b.End, false, read); err != nil {
		t.Fatal(err)
	}
	check := func() error { return b.Replay(root, s, func(Page, []byte) error { return nil }) }
	pages := b.Pages[s.Code]
	if len(pages) != 7 || check() != nil {
		t.Fatal("incomplete replay")
	}
	b.Pages[s.Code] = pages[1:]
	if check() == nil {
		t.Fatal("page removed")
	}
	b.Pages[s.Code] = pages
	if err := os.WriteFile(filepath.Join(root, pages[0].File()), []byte("bad"), 0600); err != nil {
		t.Fatal(err)
	}
	if check() == nil {
		t.Fatal("corrupt archive")
	}
}

func TestPortfolioPriceWindow(t *testing.T) {
	b := Batch{Start: "2026-12-28", PricesOnly: true, Bootstrap: true}
	stock := Stock{Code: "00668", Sector: PortfolioSector}
	if b.StartFor(stock) != Since || b.StartFor(Stock{Code: "00700"}) != b.Start {
		t.Fatal("missing first history")
	}
	b.Bootstrap = false
	if b.StartFor(stock) != b.Start {
		t.Fatal("repeated full download")
	}
	b.Backfill = map[string]bool{"02400": true, "00700": true}
	if b.StartFor(Stock{Code: "00700"}) != Since || b.StartFor(stock) != b.Start || b.StartFor(Stock{Code: "02400", Sector: PortfolioSector}) != Since {
		t.Fatal("added stock should get its own history")
	}
}
