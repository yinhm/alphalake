//go:build full

package ingest

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

func TestFXWindows(t *testing.T) {
	ctx, root := t.Context(), t.TempDir()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(root, "fx.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	day := func(s string) time.Time {
		d, e := time.Parse(time.DateOnly, s)
		if e != nil {
			t.Fatal(e)
		}
		return d
	}
	from, to := day("2024-12-31"), day("2025-01-03")
	change := ""
	calls := 0
	opts := ReferenceOptions{Python: os.Getenv("ALPHALAKE_TEST_PYTHON"), Script: "../source/safe/parse.py"}
	opts.Client = &http.Client{Transport: countryTransport(func(req *http.Request) (*http.Response, error) {
		calls++
		q := req.URL.Query()
		start, end := q.Get("startDate"), q.Get("endDate")
		if q.Get("queryYN") != "true" || len(start) != 10 || len(end) != 10 || start[:4] != end[:4] {
			t.Fatal(q)
		}
		body := fmt.Sprintf(`<input name="startDate" value="%s"><input name="endDate" value="%s"><table id="InfoTable">
<tr><th>日期</th><th>美元</th><th>欧元</th><th>日元</th><th>港元</th></tr>`, start, end)
		for _, date := range []string{"2025-01-03", "2025-01-02", "2024-12-31"} {
			if date < start || date > end || (date == "2025-01-02" && change == "omit") {
				continue
			}
			body += fmt.Sprintf("<tr><td>%s</td><td>700.11</td><td></td><td></td><td>89.111</td></tr>", date)
		}
		if change == "revise" {
			body = strings.Replace(body, "89.111", "88.222", 1)
		}
		if change == "wrong" {
			body = strings.Replace(body, start, "2025-01-01", 1)
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(body + "</table>"))}, nil
	})}
	sync := func(a, b time.Time, fail bool) []FXWindow {
		t.Helper()
		res, e := SyncFX(ctx, db, root, a, b, opts)
		if fail != (e != nil) {
			t.Fatal(res, e)
		}
		return res
	}
	first := sync(from, to, false)
	if calls != 2 || len(first) != 2 || first[0].Observations != 2 || first[1].Observations != 4 || first[1].First != "2025-01-02" || strings.Join(first[1].NoFixing, ",") != "2025-01-01" {
		t.Fatal(first)
	}
	overlap := day("2025-01-02")
	sync(overlap, to, false)
	for _, change = range []string{"revise", "omit", "wrong"} {
		w := sync(overlap, to, true)[0]
		if w.ReleaseID != 0 || w.Error == "" || (change != "wrong" && !strings.Contains(w.Error, "SAFE conflict")) {
			t.Fatal(change, w)
		}
	}
	opts.Offline = true
	replay := sync(from, to, false)
	if calls != 6 || replay[0].Inserted || replay[1].Inserted || replay[0].ReleaseID != first[0].ReleaseID || replay[1].ReleaseID != first[1].ReleaseID {
		t.Fatal(calls, replay)
	}
	sync(to, to, true)
	if calls != 6 {
		t.Fatal("offline request")
	}
	b, err := duckstore.FXRates(ctx, db, from, to, nil)
	var rates []struct {
		Day, Status string
		Fixing      string `json:"fixing_date"`
		Age         *int   `json:"age_days"`
		Value       string
		Base        string `json:"base_currency"`
	}
	if err != nil || json.Unmarshal(b, &rates) != nil || len(rates) != 8 || rates[0].Status != "same_day" || rates[2].Fixing != "2024-12-31" || rates[2].Status != "carried_forward" || rates[2].Age == nil || *rates[2].Age != 1 || rates[0].Day != "2024-12-31" || rates[0].Base != "HKD" || rates[0].Value != "0.891110000000" || rates[1].Value != "7.001100000000" {
		t.Fatal(string(b), err)
	}
	holiday := day("2025-01-01")
	if b, e := duckstore.FXRates(ctx, db, holiday, holiday, nil); e != nil || json.Unmarshal(b, &rates) != nil || len(rates) != 2 || rates[0].Fixing != "2024-12-31" || rates[1].Value != "7.001100000000" {
		t.Fatal(string(b), e)
	}
	before := day("2024-12-30")
	if b, e := duckstore.FXRates(ctx, db, before, before, nil); e != nil || strings.Count(string(b), `"status":"missing"`) != 2 || strings.Count(string(b), `"value":null`) != 2 {
		t.Fatal(string(b), e)
	}
	if b, e := duckstore.FXRates(ctx, db, from, to, &to); e != nil || strings.Count(string(b), `"status":"missing"`) != 8 {
		t.Fatal(string(b), e)
	}
	if _, err = db.Exec("UPDATE market.fx_rate SET value=1,raw_value='100' WHERE release_id=? AND base_currency='USD'", first[1].ReleaseID); err != nil {
		t.Fatal(err)
	}
	if b, e := duckstore.FXRates(ctx, db, from, to, nil); e == nil {
		t.Fatal("conflicting rates accepted", string(b))
	}
	w := sync(from, to, true)
	if w[0].Error != "" || !strings.Contains(w[1].Error, "interpretation changed") {
		t.Fatal(w)
	}
}
