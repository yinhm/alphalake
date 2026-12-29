package duckdb

import (
	"compress/gzip"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"github.com/yinhm/alphalake/internal/source/futu"
)

func TestDividendEvidenceReplacement(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	t.Setenv("ALPHALAKE_WORKSPACE", root)
	db, err := OpenInitialized(ctx, filepath.Join(root, "test.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	id, err := UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600519"})
	if err != nil {
		t.Fatal(err)
	}
	action := domain.CorporateAction{InstrumentID: id, ActionDate: time.Date(2026, 6, 26, 0, 0, 0, 0, time.UTC), ActionType: "distribution", SourceCategory: 1, SourceRecordID: "ex", Source: "tdx", CashDividendPer10: float64(float32(280.2423))}
	if err = os.Mkdir(filepath.Join(root, "futu"), 0700); err != nil {
		t.Fatal(err)
	}
	var archive string
	bind := func(process string) {
		t.Helper()
		symbol := "SH.600519"
		route := symbol + "/corporate-actions/dividends"
		body := []byte(fmt.Sprintf(`{"ret_code":0,"data":{"dividend_list":[{"statement":"Cash Dividend: 280.24 CNY Per 10 Shares (Before Tax)","process":"%s","dividend_per_share":0,"ex_date":"2026/06/26","record_date":"2026/06/25","dividend_payable_date":"2026/06/26","pub_date":"2026/04/17","fiscal_year":"2025"}]},"pagination":{"has_more":false,"limit_reached":false}}`, process))
		p := futu.Page{Code: symbol, Kind: "dividends", SHA256: fmt.Sprintf("%x", sha256.Sum256(body)), Size: len(body), Retrieved: time.Now()}
		archive = filepath.Join(root, p.File())
		f, e := os.Create(archive)
		if e != nil {
			t.Fatal(e)
		}
		z := gzip.NewWriter(f)
		if _, e = z.Write(body); e != nil {
			t.Fatal(e)
		}
		if e = z.Close(); e != nil {
			t.Fatal(e)
		}
		if e = f.Close(); e != nil {
			t.Fatal(e)
		}
		if e = saveDividendPages(ctx, db, id, symbol, []futu.DividendPage{{Page: p, Route: route}}, 123); e != nil {
			t.Fatal(e)
		}
	}
	check := func(q string) {
		t.Helper()
		var ok bool
		if e := db.QueryRow("select count(*)=1 and bool_and(" + q + ") from market.corporate_action where source='tdx'").Scan(&ok); e != nil || !ok {
			t.Fatal(q, e)
		}
	}
	replace := func() {
		t.Helper()
		if e := ReplaceCorporateActionSnapshotForRun(ctx, db, 2, id, "tdx", []domain.CorporateAction{action}, nil); e != nil {
			t.Fatal(e)
		}
	}
	bind("Implementation")
	replace()
	const matched = "dividend_match='rounded_statement' and distribution_currency='CNY' and dividend_index=1 and record_date='2026-06-25' and payable_date='2026-06-26' and cash_dividend_per_10>280.24"
	check(matched)
	replace()
	check(matched)
	if _, err = db.Exec(`ALTER TABLE market.corporate_action DROP COLUMN dividend_components;
 UPDATE meta.schema_version SET version=67`); err != nil {
		t.Fatal(err)
	}
	// Without the watchlist the old link cannot be reproduced. Roll back the DDL too.
	if err = UpgradeMarketModel(ctx, db); err == nil {
		t.Fatal("orphaned dividend link accepted")
	}
	if version, e := CurrentSchemaVersion(ctx, db); e != nil || version != 67 {
		t.Fatal(version, e)
	}
	if _, err = db.Exec(`CREATE OR REPLACE VIEW classification.watchlist AS SELECT instrument_id, 'tdx' provider, 'coverage_500' list_code FROM core.instrument`); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeMarketModel(ctx, db); err != nil {
		t.Fatal(err)
	}
	check(matched + " and dividend_components[1].ordinary_per_10=280.24 and dividend_components[1].reported_total_per_10 is null")
	action.CashDividendPer10 = 280.25
	replace()
	check("dividend_match='terms_conflict' and record_date is null and payable_date is null and distribution_currency is null")
	bind("Plan")
	replace()
	check("dividend_match='not_implemented' and dividend_artifact_id is null")
	if err = os.WriteFile(archive, []byte("bad"), 0600); err != nil {
		t.Fatal(err)
	}
	action.CashDividendPer10 = 10
	if err = ReplaceCorporateActionSnapshotForRun(ctx, db, 3, id, "tdx", []domain.CorporateAction{action}, nil); err == nil {
		t.Fatal("accepted corrupt archive")
	}
	check("cash_dividend_per_10=280.25")
}

func TestDividendComponents(t *testing.T) {
	db, err := OpenInitialized(t.Context(), filepath.Join(t.TempDir(), "ex.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(`INSERT INTO market.corporate_action(instrument_id,source,action_date,action_type,source_record_id,cash_dividend_per_10,special_dividend_per_10,distribution_currency)
 VALUES (1,'futu','2026-09-10','distribution','A',2.9,2.388,'HKD'),(1,'futu','2026-09-10','other','B',NULL,NULL,NULL)`)
	if err != nil {
		t.Fatal(err)
	}
	d := dividendInput{1, 3, 1, futu.Dividend{Year: "2026", Ex: "2026-09-10", Record: "2026-09-11", Paid: "2026-09-25", Published: "2026-08-28", Process: "Implementation", Currency: "HKD", Statement: "Cash Dividend: 0.29000 HKD Per Share,Special Dividend: 0.23880 HKD Per Share", Amount: json.Number("0.5288")}}
	check := func(q string, in ...dividendInput) {
		t.Helper()
		if e := matchDividends(t.Context(), db, "futu", 4, []int64{1}, in); e != nil {
			t.Fatal(e)
		}
		var ok bool
		if e := db.QueryRow("select countif(" + q + ")=1 AND countif(source_record_id='B' AND dividend_match IS NULL)=1 from market.corporate_action").Scan(&ok); e != nil || !ok {
			t.Fatal(q, e)
		}
	}
	check("dividend_match='exact' AND record_date IS NULL AND reported_record_date='2026-09-11' AND payable_date='2026-09-25'", d)
	check("dividend_match='ambiguous' AND payable_date IS NULL", d, d)
	check("dividend_match='no_disclosure' AND dividend_artifact_id IS NULL AND dividend_components IS NULL")
	d.Amount = "0.52879"
	check("dividend_match='statement_precision' AND dividend_components[1].reported_total_per_10=5.2879 AND cash_dividend_per_10=2.9", d)
	d.Amount = "0.52878"
	check("dividend_match='statement_precision' AND payable_date='2026-09-25'", d)
	d.Amount = "0.52877"
	check("dividend_match='source_total_conflict' AND payable_date IS NULL AND dividend_components IS NULL", d)
	d.Amount = "0.52881"
	check("dividend_match='source_total_conflict' AND payable_date IS NULL", d)
	d.Amount = "0.5288"
	d.Currency = "USD"
	check("dividend_match='currency_conflict' AND payable_date IS NULL", d)
	d.Statement = "Cash Dividend: 0.03700 USD Per Share,Special Dividend: 0.03000 USD Per Share"
	d.Amount = "0.067"
	check("dividend_match='cross_currency' AND record_date IS NULL AND distribution_currency='HKD' AND cash_dividend_per_10=2.9 AND dividend_components[1].currency='USD' AND dividend_components[1].special_per_10=.3", d)
	d.Amount = "0.06699"
	check("dividend_match='currency_conflict' AND dividend_components IS NULL", d)
	d.Statement = "Cash Dividend: 0.06700 USD Per Share"
	d.Amount = "0.067"
	check("dividend_match='currency_conflict'", d)
	d.Currency = "HKD"
	d.Amount = "0.5288"
	d.Statement = "Cash Dividend: 0.52880 HKD Per Share"
	check("dividend_match='terms_conflict' AND payable_date IS NULL", d)
	d.Statement, d.Amount = "Cash Dividend: 0.29000 HKD Per Share", "0.28999"
	s := d
	s.Position, s.Statement, s.Amount = 2, "Special Dividend: 0.23880 HKD Per Share", "0.2388"
	check("dividend_match='statement_precision' AND dividend_index=1 AND len(dividend_components)=2 AND dividend_components[2].source_index=2", s, d)
	d.Amount = "0.28998"
	check("dividend_match='source_total_conflict'", d, s)
	d.Amount = "0.29"
	s.Paid = "2026-10-30"
	check("dividend_match='ambiguous' AND payable_date IS NULL AND dividend_components IS NULL", d, s)
	s.Paid, s.Record = d.Paid, ""
	check("dividend_match='ambiguous'", d, s)
	s.Record, s.Process = d.Record, "Plan"
	check("dividend_match='not_implemented'", d, s)
	s.Process, s.Published = d.Process, "2026-09-12"
	check("dividend_match='date_conflict'", d, s)
	if _, err = db.Exec("update market.corporate_action set cash_dividend_per_10=5.8,special_dividend_per_10=null where source_record_id='A'"); err != nil {
		t.Fatal(err)
	}
	s = d
	s.Position = 2
	check("dividend_match='ambiguous'", d, s)
	s.Year, s.Published = "2025", "2026-08-01"
	check("dividend_match='exact' AND dividend_fiscal_year IS NULL AND announcement_date IS NULL AND dividend_components[2].fiscal_year='2025' AND dividend_components[2].announcement_date='2026-08-01'", s, d)
}

func TestDividendTDXAggregateAndHalfCent(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "cn.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(`INSERT INTO market.corporate_action(instrument_id,source,source_category,action_date,action_type,source_record_id,cash_dividend_per_10,raw_c1)
 SELECT 1,'tdx',1,'2026-06-02','distribution','A',v,v FROM (SELECT 9.907442::DOUBLE::FLOAT AS v)`)
	if err != nil {
		t.Fatal(err)
	}
	check := func(condition string, in ...dividendInput) {
		t.Helper()
		if e := matchDividends(ctx, db, "tdx", 1, []int64{1}, in); e != nil {
			t.Fatal(e)
		}
		var ok bool
		if e := db.QueryRow("SELECT " + condition + " FROM market.corporate_action").Scan(&ok); e != nil || !ok {
			t.Fatal(condition, e)
		}
	}
	d := dividendInput{1, 8, 1, futu.Dividend{Year: "2026", Ex: "2026-06-02", Record: "2026-06-01", Paid: "2026-06-02", Process: "Implementation", Statement: "Cash Dividend: 6.44 CNY Per 10 Shares (Before Tax)", Amount: "0"}}
	s := d
	s.Position, s.Statement = 2, "Cash Dividend: 3.47 CNY Per 10 Shares (Before Tax)"
	check("dividend_match='ambiguous' AND record_date IS NULL", d, s)
	s.Year = "2025"
	check("dividend_match='rounded_statement' AND dividend_fiscal_year IS NULL AND dividend_components[2].ordinary_per_10=3.47", d, s)
	d.Statement = "Cash Dividend: 0.33 CNY Per 10 Shares (Before Tax)"
	for _, v := range []float32{0.325, 0.32499} {
		if _, err = db.Exec("UPDATE market.corporate_action SET cash_dividend_per_10=?,raw_c1=?", float64(v), float64(v)); err != nil {
			t.Fatal(err)
		}
		if v == 0.325 {
			check("dividend_match='float_boundary' AND dividend_components[1].ordinary_per_10=.33 AND cash_dividend_per_10<.325", d)
		} else {
			check("dividend_match='terms_conflict' AND dividend_components IS NULL", d)
		}
	}
}

func TestIssuerRegistrationEvidence(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	db, err := OpenInitialized(ctx, filepath.Join(root, "issuer.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(`INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,is_primary) VALUES(1,'futu','symbol','HK.00700',true);
 INSERT INTO market.corporate_action(instrument_id,source,action_date,action_type,cash_dividend_per_10,distribution_currency,dividend_match,reported_record_date,payable_date,dividend_fiscal_year)
 VALUES(1,'futu','2026-05-15','distribution',53,'HKD','exact','2026-05-18','2026-06-01','2025')`)
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(root, "hkex")
	if err = os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	pdf := []byte("%PDF-review")
	path := filepath.Join(dir, "dividend-records.json")
	if err = os.WriteFile(filepath.Join(dir, "cash.pdf"), pdf, 0600); err != nil {
		t.Fatal(err)
	}
	notice := fmt.Sprintf(`{"Symbol":"HK.00700","Ex":"2026-05-15","Record":"2026-05-20","Deadline":"2026-05-18T16:30:00+08:00","Pay":"2026-06-01","PerShare":"5.3","FiscalYear":"2025","URL":"https://www.hkexnews.hk/listedco/listconews/sehk/2026/cash.pdf","Retrieved":"2026-06-02T00:00:00Z","SHA256":"%x"}`, sha256.Sum256(pdf))
	if err = os.WriteFile(path, []byte("["+notice+"]"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = applyIssuerRecords(ctx, db, root, 2); err != nil {
		t.Fatal(err)
	}
	var ok bool
	if err = db.QueryRow(`SELECT record_date='2026-05-20' AND reported_record_date='2026-05-18' AND transfer_deadline='2026-05-18 08:30:00+00'::TIMESTAMPTZ AND record_evidence_id IS NOT NULL FROM market.corporate_action`).Scan(&ok); err != nil || !ok {
		t.Fatal(err, ok)
	}
	if err = os.WriteFile(path, []byte("["+notice+","+notice+"]"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = applyIssuerRecords(ctx, db, root, 2); err == nil {
		t.Fatal("duplicate notices accepted")
	}
	if err = os.WriteFile(filepath.Join(dir, "cash.pdf"), []byte("%PDF-changed"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = applyIssuerRecords(ctx, db, root, 2); err == nil {
		t.Fatal("bad notice accepted")
	}
}
