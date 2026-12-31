package duckdb

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/json"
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
	if err := os.Mkdir(filepath.Join(root, "sse"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, futu.MembershipFile), []byte("{}"), 0600); err != nil {
		t.Fatal(err)
	}
	stocks := []futu.Stock{{Code: "00700", Name: "腾讯控股", Sector: "互联网与平台"}}
	batch := futu.Batch{Start: futu.Since, End: "2026-12-28", Pages: map[string][]futu.Page{}}
	makeBatch := func(currency string) {
		batch.Pages["00700"] = nil
		for i, kind := range []string{"daily", "rehab", "income", "balance", "cashflow"} {
			path := fmt.Sprintf("financials/statements?financial_type=11&limit=50&statement_type=%d", i-1)
			data := `"report_list":[{"date_time":1767110400000,"financial_type":7,"fiscal_year":2025,"period_text":"2025/FY","currency_code":"` + currency + `","accounting_standards":"IAS","structure_name":"NORMAL_HK","auditor_report":null,"item_list":[{"field_id":1,"display_name":"Total Revenue","value_type":"amount","data":12345678910.57}]}]`
			if kind == "balance" {
				data = strings.Replace(data, "Total Revenue", "Total Assets", 1)
				data = strings.Replace(data, "10.57}", `10.57},{"field_id":71,"display_name":"Other Loans: Current Liabilities","value_type":"amount","data":23.45}`, 1)
			}
			if kind == "cashflow" {
				data = strings.Replace(data, "Total Revenue", "Operating Cash Flow", 1)
				data = strings.Replace(data, "10.57}", `10.57},{"field_id":71,"display_name":"Purchase of Fixed Assets","value_type":"amount","data":-1.23}`, 1)
			}
			if kind == "daily" {
				path = "history-kline?autype=0&end=" + batch.End + "&ktype=2&start=" + batch.Start
				data = `"kline_list":[{"date":20261228,"open":355,"high":356,"low":350,"close":351.8,"turnover":164000,"volume":450},{"date":20261228,"open":355,"high":350,"low":347,"close":349,"turnover":1,"volume":1}]`
			}
			if kind == "rehab" {
				path = "corporate-actions/rehab"
				data = `"rehabs":[{"ex_div_date":"2026-05-15","action_types":["DIVIDEND","SPECIALDIVIDEND","ALLOT","BONUS_STK","INTOSHARES"],"desc_sc":"股息5.3HKD，特别股息0.0175HKD，10股配1股@14HKD","per_cash_div":5.3,"special_dividend":0.0175,"allot_base":1000000,"allot_ert":100000,"allotment_price":14,"bonus_base":10,"bonus_ert":1,"transfer_base":100,"transfer_ert":20,"cum_forward_adj_factorA":1,"cum_forward_adj_factorB":-5.3,"cum_backward_adj_factorA":5.4243193,"cum_backward_adj_factorB":128.144087732},{"ex_div_date":"2026-12-30","action_types":["ALLOT"],"desc_sc":null,"per_cash_div":0,"cum_forward_adj_factorA":0,"cum_forward_adj_factorB":0,"cum_backward_adj_factorA":0,"cum_backward_adj_factorB":0}]`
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
	a, e := publishHK(ctx, db, root, stocks, batch, "", nil)
	if e != nil || a.Stocks != 1 || a.Actions != 1 || a.Daily != 1 || a.Excluded != 1 || a.Statements != 3 {
		t.Fatal(a, e)
	}
	var ok bool
	checkTerms := func() {
		t.Helper()
		if err := db.QueryRow(`SELECT count(*)=1 AND bool_and(cash_dividend_per_10=53 AND special_dividend_per_10=0.175 AND distribution_currency='HKD'
            AND rights_price=14 AND rights_per_10=1 AND bonus_or_split_per_10=3 AND scale_factor IS NULL)
            FROM market.corporate_action`).Scan(&ok); err != nil || !ok {
			t.Fatal(err, ok)
		}
	}
	checkTerms()
	if e = db.QueryRow(`SELECT count(*)=3 AND min(fixed_asset_purchase_cash_flow)=-1.23 AND min(other_current_loans)=23.45 AND bool_and(report_period=DATE '2025-12-31' AND currency='CNY' AND quote_currency='HKD' AND coalesce(total_operating_revenue,total_assets,operating_cash_flow_cumulative)=12345678910.57) FROM fundamental.report`).Scan(&ok); e != nil || !ok {
		t.Fatal(ok, e)
	}
	end := time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC)
	if docs, err := CurrentReportSources(ctx, db, "HK.00700", end); err != nil || len(docs) != 3 || !bytes.Contains(docs[0]["report"].(json.RawMessage), []byte("12345678910.57")) {
		t.Fatal(err)
	}
	var last string
	if e = db.QueryRow("SELECT checkpoint_after FROM meta.ingest_run WHERE ingest_run_id=?", a.Run).Scan(&last); e != nil {
		t.Fatal(e)
	}
	replay, e := publishHK(ctx, db, root, stocks, batch, last, nil)
	if e != nil || !replay.Replayed || replay.Run != a.Run {
		t.Fatal(replay, e)
	}
	batch.Start = batch.End
	batch.End = "2026-12-29"
	makeBatch("bad")
	if _, e = publishHK(ctx, db, root, stocks, batch, last, nil); e == nil || !strings.Contains(e.Error(), "Constraint") {
		t.Fatal(e)
	}
	if e = db.QueryRow(`SELECT count(*)=1 AND min(ingest_run_id)=? FROM market.quote_evidence`, a.Run).Scan(&ok); e != nil || !ok {
		t.Fatal(ok, e)
	}
	makeBatch("CNY")
	if _, e = publishHK(ctx, db, root, stocks, batch, last, nil); e != nil {
		t.Fatal(e)
	}
	if e = db.QueryRow(`SELECT count(*)=2 AND (SELECT count(*)=1 FROM market.ohlcv_daily) AND (SELECT count(*)=3 FROM fundamental.report) FROM market.quote_evidence`).Scan(&ok); e != nil || !ok {
		t.Fatal(ok, e)
	}
	priceBatch := batch
	priceBatch.PricesOnly = true
	priceBatch.Pages = map[string][]futu.Page{"00700": batch.Pages["00700"][:2]}
	result, err := publishHK(ctx, db, root, stocks, priceBatch, "", nil)
	if err != nil || result.Stocks != 1 || result.Excluded != 1 {
		t.Fatal(result, err)
	}
	if err = db.QueryRow("SELECT history_synced AND (SELECT count(*)=3 FROM fundamental.report) FROM market.ohlcv_daily").Scan(&ok); err != nil || !ok {
		t.Fatal(err, ok)
	}
	if err := db.QueryRow("SELECT checkpoint_after FROM meta.ingest_run WHERE ingest_run_id=?", result.Run).Scan(&last); err != nil {
		t.Fatal(err)
	}
	changed := priceBatch
	changed.Pages = map[string][]futu.Page{"00700": batch.Pages["00700"][:1], "02400": {}}
	extended := append(stocks, futu.Stock{Code: "02400", Sector: futu.PortfolioSector})
	if _, err := publishHK(ctx, db, root, extended, changed, last, map[string]bool{"02400": true}); err == nil || !strings.Contains(err.Error(), "同日归档变更") {
		t.Fatal("accepted changed prior pages during extension", err)
	}
	if checkHKCutoff(ctx, db, "2026-12-28") == nil {
		t.Fatal("accepted stale action history")
	}
	if _, err := db.Exec(removeActionTerms + `UPDATE meta.schema_version SET version=63;
        UPDATE market.corporate_action SET rights_price=NULL,rights_per_10=NULL,bonus_or_split_per_10=NULL`); err != nil {
		t.Fatal(err)
	}
	page := filepath.Join(root, batch.Pages["00700"][1].File())
	original, err := os.ReadFile(page)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(page, []byte("damaged"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeMarketModel(ctx, db); err == nil {
		t.Fatal("accepted damaged corporate action evidence")
	}
	if v, e := CurrentSchemaVersion(ctx, db); e != nil || v != 63 {
		t.Fatal(v, e)
	}
	if err = os.WriteFile(page, original, 0600); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeMarketModel(ctx, db); err != nil {
		t.Fatal(err)
	}
	checkTerms()
	if err := os.WriteFile(filepath.Join(root, batch.Pages["00700"][2].File()), []byte("damaged"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := CurrentReportSources(ctx, db, "HK.00700", end); err == nil {
		t.Fatal("accepted corrupt evidence")
	}
}

func TestMarketModelFiscalIdentityAndRevisions(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "report.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	exec := func(s string) {
		t.Helper()
		if _, err := db.Exec(s); err != nil {
			t.Fatal(err)
		}
	}
	verify := func(q string) {
		t.Helper()
		var ok bool
		if e := db.QueryRow(q).Scan(&ok); e != nil || !ok {
			t.Fatalf("%s: %v %v", q, ok, e)
		}
	}
	exec(`INSERT INTO core.instrument(instrument_id,instrument_type,exchange_mic,currency) VALUES(1,'equity','XHKG','HKD'),(2,'equity','XSHE','CNY');
 INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,is_primary) VALUES(1,'futu','symbol','HK.00700',true),(2,'tdx','symbol','sz000700',true);
 INSERT INTO meta.artifact(artifact_id,source,dataset,source_locator,sha256,content_length,fetched_at) VALUES
 (7,'futu','income','HK.00700/income/first','one',1,now()),(8,'futu','income','HK.00700/income/second','two',1,now()),
 (9,'tdx','professional_financial','example','three',1,now()),
 (10,'tdx','professional_financial','earlier','four',1,now()-INTERVAL 1 DAY);
 INSERT INTO fundamental.source_record VALUES(9,9,1,'000700',0,584,'2024-09-30',2),(10,10,1,'000700',0,584,'2024-09-30',2);
 INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,report_period,ingest_run_id,net_income_ytd,revenue_cumulative)
 VALUES(9,2,'2024-09-30',1,51,NULL),(10,2,'2024-09-30',1,49,120);
 INSERT INTO market.ohlcv_daily(instrument_id,trade_date,source,version_id,history_synced,ingest_run_id)
 VALUES(1,'2024-01-02','futu',1,true,1),(1,'2024-04-09','futu',2,true,1),
 (1,'2024-04-12','futu',3,true,1),(1,'2025-03-11','futu',4,true,1),(1,'2025-03-12','futu',5,true,1);
 INSERT INTO market.corporate_action(instrument_id,action_date,action_type,source_category,source) VALUES(1,'2024-01-01','distribution',1,'tdx');`)
	const report = `INSERT INTO hk_reports VALUES(1,'income','2024-09-30',5,2025,'2025/Q6','USD','IAS','NORMAL_HK',NULL,
 [{'field_id':45,'display_name':'Net Profit','value_type':'amount','data':1.01},
 {'field_id':51,'display_name':'Net Income to Parent Company','value_type':'amount','data':0.88}],7,1,1);`
	const actions = `INSERT INTO hk_actions VALUES
 (1,'2024-01-02',['SPLIT'],'anchor',NULL,0.125,-2.3125,2,0,10,1),
 (1,'2024-04-10',['DIVIDEND'],'first',1.25,0.25,-2.3125,2,2.5,10,1),
 (1,'2025-03-12',['SPLIT'],'second',NULL,0.25,-2,4,2.5,10,1),
 (1,'2025-03-13',['SPLIT'],'after final bar',NULL,0.5,-2,8,2.5,10,1);`
	exec(futuStageSQL + report + actions + `INSERT INTO hk_reports SELECT * REPLACE(1 AS period_type,'2025/Q1' AS period_text,2 AS report_index) FROM hk_reports;` + futuPublishSQL)
	verify(`SELECT count(*)=2 AND count(DISTINCT fiscal_period)=2 AND bool_and(fiscal_year=2025 AND currency='USD' AND quote_currency='HKD' AND net_income_ytd=1.01 AND net_income_parent_ytd=0.88 AND field_count=2 AND announcement_time IS NULL AND revenue_cumulative IS NULL) FROM fundamental.report WHERE instrument_id=1`)
	verify(`SELECT count(*)=1 AND min(currency)='CNY' AND min(fiscal_period)='9M' AND min(net_income_ytd)=51 AND count(revenue_cumulative)=0 FROM fundamental.report WHERE instrument_id=2`)
	verify(`SELECT count(*)=0 FROM fundamental.financial_observations('HK.00700',NULL,NULL,NULL)`)
	verify(`SELECT count(*)=1 AND min(unit)='USD/share' FROM fundamental.fields_in('USD') WHERE canonical_field=(SELECT min(canonical_field) FROM fundamental.field WHERE value_kind='per_share')`)
	verify(`SELECT count(*)=3 AND countif(effective_from='2024-01-02' AND effective_to='2024-04-09' AND qfq_add=-0.625 AND hfq_mul=1 AND hfq_add=0)=1
 AND countif(effective_from='2024-04-12' AND effective_to='2025-03-11' AND qfq_mul=0.5 AND qfq_add=0 AND hfq_add=1.25)=1
 AND countif(effective_from='2025-03-12' AND effective_to IS NULL AND qfq_mul=1 AND qfq_add=0 AND hfq_mul=2)=1 FROM market.adjustment_segment`)
	verify(`SELECT count(*)=5 AND countif(source='tdx')=1 AND countif(cash_dividend_per_10=12.5)=1 AND countif(source='futu' AND cash_dividend_per_10 IS NULL)=3 FROM market.corporate_action`)
	revised := strings.NewReplacer("1.01", "0", ",7,1,1", ",8,1,2").Replace(report)
	tx, err := db.Begin()
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(futuStageSQL + strings.Replace(revised, "Net Profit", "Changed", 1) + actions + futuPublishSQL); err == nil || !strings.Contains(err.Error(), "invalid mapped amount") {
		t.Fatalf("label drift: %v", err)
	}
	if err = tx.Rollback(); err != nil {
		t.Fatal(err)
	}
	verify(`SELECT count(*)=2 AND min(net_income_ytd)=1.01 FROM fundamental.report WHERE source='futu'`)
	exec(futuStageSQL + revised + actions + futuPublishSQL)
	verify(`SELECT count(*)=2 AND countif(fiscal_period='Q1' AND net_income_ytd=1.01 AND artifact_id=7)=1 AND countif(fiscal_period='H1' AND net_income_ytd=0 AND artifact_id=8)=1 FROM fundamental.report WHERE source='futu'`)
	verify(`SELECT count(*)=5 FROM fundamental.source_record`)
	verify(`SELECT count(*)=2 FROM fundamental.report_context`)
}

func TestMarketModelUpgradeRejectsOrphans(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "candidate.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if _, err = db.Exec(removeMarketModel + futuStageSQL + `
 UPDATE meta.schema_version SET version=62;
 CREATE TABLE core.hk_tracking(code VARCHAR,instrument_id BIGINT,research_group VARCHAR,membership_date DATE,membership_sha256 VARCHAR);
 CREATE TABLE fundamental.futu_statement AS FROM hk_reports;
 CREATE TABLE market.futu_rehab AS FROM hk_actions;
 CREATE VIEW market.hk_tracking_status AS FROM core.hk_tracking;
 DROP TABLE hk_reports; DROP TABLE hk_actions;
 INSERT INTO market.futu_rehab(instrument_id) VALUES(111)`); err != nil {
		t.Fatal(err)
	}
	if e := UpgradeMarketModel(ctx, db); e == nil || !strings.Contains(e.Error(), "unmatched") {
		t.Fatal(e)
	}
	if v, e := CurrentSchemaVersion(ctx, db); e != nil || v != 62 {
		t.Fatal(v, e)
	}
	if _, err = db.Exec("DELETE FROM market.futu_rehab"); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeMarketModel(ctx, db); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeMarketModel(ctx, db); err == nil {
		t.Fatal("repeated upgrade accepted")
	}
}

func TestHKPriceScope(t *testing.T) {
	stocks := []futu.Stock{{Code: "00700"}, {Code: "00668"}, {Code: "02400"}}
	subset, a, err := hkPriceScope(stocks, []string{"00668.HK", "00700.HK"})
	if err != nil || len(subset) != 2 || subset[0].Code != "00700" || a == "" {
		t.Fatal(subset, a, err)
	}
	_, b, err := hkPriceScope(stocks, []string{"00700.HK", "00668.HK"})
	if err != nil || a != b || hkDataset(true, a) == hkDataset(true, "") {
		t.Fatal(b, err)
	}
	for _, bad := range [][]string{{}, {"00700.HK", "00700.HK"}, {"00001.HK"}} {
		if _, _, err := hkPriceScope(stocks, bad); err == nil {
			t.Fatal(bad)
		}
	}
}
