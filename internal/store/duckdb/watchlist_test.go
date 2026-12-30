package duckdb

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestImportCoverageWatchlist(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	db, err := OpenInitialized(ctx, filepath.Join(root, "scope.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if err = os.MkdirAll(filepath.Join(root, "derived/coverage-universe"), 0700); err != nil {
		t.Fatal(err)
	}
	if _, err = db.Exec(`INSERT INTO core.instrument(instrument_id,exchange_mic,instrument_type,currency)
 SELECT i,'XSHE','equity','CNY' FROM range(1,501) t(i);
 INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,is_primary)
 SELECT i,'tdx','symbol','sz'||lpad(i::VARCHAR,6,'0'),true FROM range(1,501) t(i)`); err != nil {
		t.Fatal(err)
	}
	write := func(file string, v any) string {
		t.Helper()
		data, e := json.Marshal(v)
		if e != nil {
			t.Fatal(e)
		}
		if e = os.WriteFile(filepath.Join(root, file), data, 0600); e != nil {
			t.Fatal(e)
		}
		return fmt.Sprintf("%x", sha256.Sum256(data))
	}
	const frozen = "2026-10-29T07:35:37Z"
	var members []map[string]any
	for i := 1; i <= 500; i++ {
		tier := "core"
		if i > 400 {
			tier = "expansion"
		}
		members = append(members, map[string]any{"ticker": fmt.Sprintf("%06d.SZ", i), "instrument_id": i, "pool": tier})
	}
	save := func() {
		write("derived/coverage-universe/current.json", map[string]any{"frozen_at": frozen, "coverage_file": "coverage.json", "scope_file": "scope.json",
			"coverage_sha256": write("coverage.json", map[string]any{"frozen_at": frozen, "formal": members, "reserve": []string{"999999.SZ"}}),
			"scope_sha256":    write("scope.json", members)})
	}
	save()
	if err = ImportCoverageWatchlist(ctx, db); err != nil {
		t.Fatal(err)
	}
	if members, e := CoverageInstruments(ctx, db); e != nil || len(members) != 500 || members[0].Instrument.InstrumentID != 1 || members[499].Identifier.Value != "sz000500" {
		t.Fatal(e, len(members))
	}
	if _, err = db.Exec(`INSERT INTO market.ohlcv_daily(instrument_id,trade_date,source,version_id,history_synced,ingest_run_id)
        VALUES(1,'2026-12-25','tdx',1,true,1),(1,'2026-12-29','tdx',2,false,2),(2,'2026-12-29','tdx',3,false,2);
        INSERT INTO market.share_capital(instrument_id,effective_date,source,source_category,source_record_id,total_shares,float_shares)
        VALUES(1,'2026-12-25','tdx',5,'first',100,70),(1,'2026-12-28','tdx',5,'later',200,90),
              (2,'2026-12-25','tdx',5,'first',100,50);
        INSERT INTO market.corporate_action(instrument_id,action_date,action_type,source)
        VALUES(1,'2026-12-25','distribution','tdx'),(1,'2026-12-28','share_capital_change','tdx');`); err != nil {
		t.Fatal(err)
	}
	var checked bool
	if err = db.QueryRow(`SELECT countif(instrument_id=1 AND daily_rows=2 AND history_rows=1 AND history_through='2026-12-25'
        AND last_trade_date='2026-12-29' AND actions=2 AND actions_after_history=1 AND capital_date='2026-12-25'
        AND total_shares=100 AND float_shares=70)=1
        AND countif(instrument_id=2 AND history_rows=0 AND actions_after_history IS NULL AND total_shares IS NULL)=1
        FROM market.tracking_status`).Scan(&checked); err != nil || !checked {
		t.Fatal(err, checked)
	}
	write("scope.json", members[:499])
	if _, err = CoverageInstruments(ctx, db); err == nil {
		t.Fatal("used tampered scope for sync")
	}
	if err = ImportCoverageWatchlist(ctx, db); err == nil {
		t.Fatal("tampered scope accepted")
	}
	members[0]["instrument_id"] = 500
	save()
	if _, e := CoverageInstruments(ctx, db); e == nil {
		t.Fatal("used crossed identities for sync")
	}
	if err = ImportCoverageWatchlist(ctx, db); err == nil {
		t.Fatal("crossed identity accepted")
	}
	var valid bool
	if err = db.QueryRow(`SELECT count(*)=500 AND countif(group_code='core')=400 AND countif(group_code='expansion')=100
 AND countif(symbol='sz000001' AND instrument_id=1)=1 AND (SELECT count(*)=1 FROM meta.ingest_run WHERE dataset='watchlist')
 FROM classification.watchlist WHERE list_code='coverage_500'`).Scan(&valid); err != nil || !valid {
		t.Fatal(err, valid)
	}
}

func TestPortfolioFunds(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	t.Setenv("ALPHALAKE_WORKSPACE", root)
	db, err := OpenInitialized(ctx, filepath.Join(root, "funds.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if funds, e := PortfolioFunds(ctx, db, false); e != nil || len(funds) != 0 {
		t.Fatal(funds, e)
	}
	_, err = db.Exec(`INSERT INTO core.instrument(instrument_id,instrument_type,exchange_mic,currency) VALUES
 (1,'etf','XSHE','CNY'),(2,'etf','XSHG','CNY'),(3,'equity','XSHG','CNY');
 INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,is_primary) VALUES
 (1,'tdx','symbol','sz161130',true),(2,'tdx','symbol','sh511880',true),(3,'tdx','symbol','sh600000',true);
 INSERT INTO market.trading_calendar(trade_date,exchange_mic,is_open,source) VALUES ('2026-12-30','XSHG',true,'hkex'),('2026-12-30','XSHE',true,'hkex');
 INSERT INTO market.ohlcv_daily(instrument_id,source,trade_date,close,volume,version_id,history_synced,ingest_run_id) VALUES
 (1,'tdx','2026-12-30',4.528,2228900,1,true,1),(2,'tdx','2026-12-30',100.045,161427900,2,true,1)`)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.Mkdir(filepath.Join(root, "portfolio"), 0700); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "portfolio/funds.json")
	write := func(s string) {
		if e := os.WriteFile(path, []byte(s), 0600); e != nil {
			t.Fatal(e)
		}
	}
	write(`{"date":"2025-01-01","symbols":["sz161130","sh511880"]}`)
	for _, register := range []bool{true, true, false} {
		if funds, e := PortfolioFunds(ctx, db, register); e != nil || len(funds) != 2 {
			t.Fatal(funds, e)
		}
	}
	day, _ := time.Parse(time.DateOnly, "2026-12-30")
	for _, symbols := range [][]string{nil, {"161130.SZ", "511880.SH"}} {
		raw, e := PortfolioPrices(ctx, db, day, symbols, day, time.Time{}, false)
		var result struct {
			Prices []struct {
				Symbol string
				Close  float64
			}
		}
		if e != nil || json.Unmarshal(raw, &result) != nil || len(result.Prices) != 2 || result.Prices[0].Symbol != "161130.SZ" || result.Prices[0].Close != 4.528 || result.Prices[1].Symbol != "511880.SH" || result.Prices[1].Close != 100.045 {
			t.Fatal(e, string(raw))
		}
	}
	path = filepath.Join(root, "portfolio/equities.json")
	write(`{"date":"2025-01-01","symbols":["sz161130"]}`)
	if _, e := PortfolioEquities(ctx, db, true); e == nil {
		t.Fatal("accepted ETF as equity")
	}
	write(`{"date":"2025-01-01","symbols":["sh600000"]}`)
	for _, register := range []bool{true, false} {
		stocks, e := PortfolioEquities(ctx, db, register)
		if e != nil || len(stocks) != 1 || stocks[0].Identifier.Value != "sh600000" {
			t.Fatal(stocks, e)
		}
	}
	if err = saveWatchlist(ctx, db, "coverage_500", "沪深研究覆盖", day, "duplicate.json", []byte("{}"), []watchMember{{3, "sh600000", "core", "XSHG", "CNY"}}); err == nil {
		t.Fatal("accepted duplicate coverage")
	}
	path = filepath.Join(root, "portfolio/funds.json")
	write(`{"date":"2025-01-01","symbols":["sz161130"]}`)
	if _, e := PortfolioFunds(ctx, db, false); e == nil {
		t.Fatal("accepted unapproved edit")
	}
	write(`{"date":"2025-01-01","symbols":["sh600000"]}`)
	if _, e := PortfolioFunds(ctx, db, true); e == nil {
		t.Fatal("accepted equity")
	}
	if e := os.Remove(path); e != nil {
		t.Fatal(e)
	}
	if _, e := PortfolioFunds(ctx, db, false); e == nil {
		t.Fatal("lost fund list")
	}
}
