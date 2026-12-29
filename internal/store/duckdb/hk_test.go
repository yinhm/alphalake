package duckdb

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/source/futu"
)

func TestHKTracking(t *testing.T) {
	root := t.TempDir()
	ctx := t.Context()
	db, e := OpenInitialized(ctx, filepath.Join(root, "main.duckdb"))
	if e != nil {
		t.Fatal(e)
	}
	defer db.Close()
	if err := os.Mkdir(filepath.Join(root, "futu"), 0700); err != nil {
		t.Fatal(err)
	}
	stocks := []futu.Stock{{Code: "00700", Name: "腾讯控股", Sector: "互联网与平台"}}
	batch := futu.Batch{Start: futu.Since, End: "2026-12-28", Pages: map[string][]futu.Page{}}
	makeBatch := func(currency string) {
		batch.Pages["00700"] = nil
		for i, kind := range []string{"daily", "rehab", "income", "balance", "cashflow"} {
			path := fmt.Sprintf("financials/statements?financial_type=11&limit=50&statement_type=%d", i-1)
			data := `"report_list":[{"date_time":1767110400000,"financial_type":7,"fiscal_year":2025,"period_text":"2025/FY","currency_code":"` + currency + `","accounting_standards":"IAS","structure_name":"NORMAL_HK","auditor_report":null,"item_list":[{"field_id":1,"display_name":"Total Revenue","value_type":"amount","data":12345678910.57}]}]`
			if kind == "daily" {
				path = "history-kline?autype=0&end=" + batch.End + "&ktype=2&start=" + batch.Start
				data = `"kline_list":[{"date":20261228,"open":355,"high":356,"low":350,"close":351.8,"turnover":164000,"volume":450},{"date":20261228,"open":355,"high":350,"low":347,"close":349,"turnover":1,"volume":1}]`
			}
			if kind == "rehab" {
				path = "corporate-actions/rehab"
				data = `"rehabs":[{"ex_div_date":"2026-05-15","action_types":["DIVIDEND"],"desc_sc":"股息","per_cash_div":5.3,"cum_forward_adj_factorA":1,"cum_forward_adj_factorB":-5.3,"cum_backward_adj_factorA":5.4243193,"cum_backward_adj_factorB":128.144087732},{"ex_div_date":"2026-12-30","action_types":["ALLOT"],"desc_sc":null,"per_cash_div":0,"cum_forward_adj_factorA":0,"cum_forward_adj_factorB":0,"cum_backward_adj_factorA":0,"cum_backward_adj_factorB":0}]`
			}
			raw := []byte(`{"ret_code":0,"data":{` + data + `},"pagination":{"has_more":false}}`)
			page := futu.Page{Code: "00700", Kind: kind, SHA256: fmt.Sprintf("%x", sha256.Sum256(raw)), RequestSHA256: fmt.Sprintf("%x", sha256.Sum256([]byte("HK.00700/"+path))), Retrieved: time.Now().UTC(), Size: len(raw)}
			var buf bytes.Buffer
			z := gzip.NewWriter(&buf)
			if _, e := z.Write(raw); e != nil {
				t.Fatal(e)
			}
			if e := z.Close(); e != nil {
				t.Fatal(e)
			}
			if e := os.WriteFile(filepath.Join(root, page.File()), buf.Bytes(), 0600); e != nil {
				t.Fatal(e)
			}
			batch.Pages["00700"] = append(batch.Pages["00700"], page)
		}
	}
	makeBatch("CNY")
	a, e := publishHK(ctx, db, root, stocks, batch, "")
	if e != nil || a.Stocks != 1 || a.Actions != 1 || a.Daily != 1 || a.Excluded != 1 || a.Statements != 3 {
		t.Fatal(a, e)
	}
	var ok bool
	if e = db.QueryRow(`SELECT count(*)=3 AND bool_and(report_period=DATE '2025-12-31' AND currency='CNY' AND items[1].data=12345678910.57) FROM fundamental.futu_statement`).Scan(&ok); e != nil || !ok {
		t.Fatal(ok, e)
	}
	var last string
	if e = db.QueryRow("SELECT checkpoint_after FROM meta.ingest_run WHERE ingest_run_id=?", a.Run).Scan(&last); e != nil {
		t.Fatal(e)
	}
	replay, e := publishHK(ctx, db, root, stocks, batch, last)
	if e != nil || !replay.Replayed || replay.Run != a.Run {
		t.Fatal(replay, e)
	}
	batch.Start = batch.End
	batch.End = "2026-12-29"
	makeBatch("bad")
	if _, e = publishHK(ctx, db, root, stocks, batch, last); e == nil || !strings.Contains(e.Error(), "Constraint") {
		t.Fatal(e)
	}
	if e = db.QueryRow(`SELECT count(*)=1 AND min(ingest_run_id)=? FROM market.quote_evidence`, a.Run).Scan(&ok); e != nil || !ok {
		t.Fatal(ok, e)
	}
	makeBatch("CNY")
	if _, e = publishHK(ctx, db, root, stocks, batch, last); e != nil {
		t.Fatal(e)
	}
	if e = db.QueryRow(`SELECT count(*)=2 AND (SELECT count(*)=1 FROM market.ohlcv_daily) AND (SELECT count(*)=3 FROM fundamental.futu_statement) FROM market.quote_evidence`).Scan(&ok); e != nil || !ok {
		t.Fatal(ok, e)
	}
}
