package duckdb

import (
	"encoding/json"
	"path/filepath"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	"github.com/yinhm/alphalake/internal/source/portfolio"
)

func TestPortfolioMarket(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	t.Setenv("ALPHALAKE_WORKSPACE", root)
	db, err := OpenInitialized(ctx, filepath.Join(root, "portfolio.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(`
 INSERT INTO core.instrument(instrument_type,exchange_mic,currency) VALUES
 ('equity','XSHG','CNY'),('equity','XHKG','HKD'),('index','XSHG','CNY');
 INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,is_primary) VALUES
 (1,'tdx','symbol','sh600600',true),(2,'futu','symbol','HK.00168',true),(3,'tdx','symbol','sh000300',true);
 CREATE OR REPLACE VIEW classification.watchlist AS SELECT instrument_id,identifier_value AS symbol, provider,
 IF(provider='tdx','coverage_500','southbound_100') AS list_code FROM core.instrument_identifier WHERE instrument_id IN(1,2);
 INSERT INTO market.ohlcv_daily(instrument_id,source,trade_date,close,volume,version_id,history_synced,ingest_run_id) VALUES
 (1,'tdx','2024-02-08',10,500,101,true,90),(1,'tdx','2024-02-19',11,600,102,true,90),
 (2,'futu','2024-02-08',12,500,103,true,91),(2,'futu','2024-02-19',13,0,104,true,91)`)
	if err != nil {
		t.Fatal(err)
	}
	day := func(s string) time.Time {
		v, e := time.Parse(time.DateOnly, s)
		if e != nil {
			t.Fatal(e)
		}
		return v
	}
	bar := domain.DailyBar{Source: "tencent", TradeDate: day("2024-02-08"), Open: 10, Close: 11, High: 11, Low: 9}
	next := bar
	next.TradeDate = day("2024-02-09")
	s := portfolio.Snapshot{
		Days:    []portfolio.Day{{Date: "2024-02-08", CN: 15, HK: 16, South: 16}, {Date: "2024-02-09", HK: 12}, {Date: "2024-02-10"}, {Date: "2024-02-19", CN: 15, HK: 16, South: 16}},
		Pairs:   map[string]string{"00168": "sh600600"},
		Indices: map[string][]domain.DailyBar{"sh000300": {bar}, "hkHSI": {bar, next}},
	}
	publish := func() error {
		run, e := StartIngestRun(ctx, db, "tencent", "daily_ohlcv", nil)
		if e != nil {
			t.Fatal(e)
		}
		return PublishPortfolio(ctx, db, run, s, &PortfolioReceipt{Through: "2024-02-19"})
	}
	for range 2 {
		if err = publish(); err != nil {
			t.Fatal(err)
		}
	}
	var ok bool
	err = db.QueryRow(`SELECT (SELECT count(*) FROM core.company)=1 AND (SELECT count(company_id) FROM core.instrument)=2 AND
 (SELECT count(*) FROM meta.daily_receipt)=3 AND (SELECT count(*) FROM market.ohlcv_daily WHERE source='tencent' AND volume IS NULL AND amount IS NULL)=3 AND
 (SELECT count(*) FROM market.trading_calendar)=16`).Scan(&ok)
	if err != nil || !ok {
		t.Fatal("replay", err)
	}
	query := func(date, symbol string) map[string]any {
		body, e := PortfolioPrices(ctx, db, day(date), nil, time.Time{}, time.Time{}, false)
		if e != nil {
			t.Fatal(e)
		}
		var resp struct{ Prices []map[string]any }
		if e = json.Unmarshal(body, &resp); e != nil || len(resp.Prices) != 4 {
			t.Fatal(e, string(body))
		}
		for _, p := range resp.Prices {
			if p["symbol"] == symbol {
				return p
			}
		}
		t.Fatal(symbol)
		return nil
	}
	a := query("2024-02-09", "600600.SH")
	h := query("2024-02-09", "00168.HK")
	if a["price_status"] != "closed_carried" || a["close_cny"] != 10.0 || a["price_date"] != "2024-02-08" || a["company_id"] != h["company_id"] ||
		h["price_status"] != "last_available" || h["close"] != 12.0 || h["last_close"] != 12.0 || h["southbound_open"] != false {
		t.Fatal(a, h)
	}
	for _, date := range []string{"2024-02-10", "2024-02-19", "2024-02-20"} {
		if p := query(date, "00168.HK"); p["price_status"] != "last_available" || p["price_date"] != "2024-02-08" || p["close"] != 12.0 || p["close_cny"] != nil {
			t.Fatal(p)
		}
	}
	if p := query("2024-02-08", "00168.HK"); p["close"] != 12.0 || p["fx_status"] != "missing" || p["close_cny"] != nil {
		t.Fatal(p)
	}
	if p := query("2024-02-09", "hkHSI"); p["close"] != 11.0 || p["close_cny"] != nil {
		t.Fatal(p)
	}
	if _, err = db.Exec("INSERT INTO market.corporate_action(instrument_id,source,action_date,action_type) VALUES (2,'futu','2024-02-09','scale'),(2,'futu','2024-02-08','distribution')"); err != nil {
		t.Fatal(err)
	}
	body, e := PortfolioPrices(ctx, db, day("2024-02-10"), []string{"00168.HK", "000300.SH", "600001.SH"}, day("2024-02-08"), time.Time{}, false)
	var custom struct {
		Prices, Actions []map[string]any
		HKD             map[string]any
	}
	if e != nil || json.Unmarshal(body, &custom) != nil || len(custom.Prices) != 3 || len(custom.Actions) != 1 || custom.Actions[0]["action_type"] != "scale" || custom.HKD["status"] != "missing" {
		t.Fatal(e, string(body))
	}
	body, e = PortfolioPrices(ctx, db, day("2024-02-10"), []string{"00168.HK", "600600.SH"}, day("2024-02-08"), day("2024-02-08"), false)
	var series struct {
		History []struct {
			Day    string
			South  bool `json:"southbound_open"`
			Prices map[string]struct {
				Close    *float64
				Tradeday bool
			}
		}
	}
	if e != nil || json.Unmarshal(body, &series) != nil || len(series.History) != 3 ||
		!series.History[0].South || series.History[1].South || !series.History[0].Prices["600600.SH"].Tradeday || series.History[1].Prices["600600.SH"].Tradeday ||
		series.History[1].Day != "2024-02-09" || len(series.History[1].Prices) != 4 ||
		series.History[1].Prices["600600.SH"].Close == nil || *series.History[1].Prices["600600.SH"].Close != 10 ||
		series.History[2].Prices["00168.HK"].Close != nil || series.History[0].Prices["hkHSI"].Close == nil {
		t.Fatal(e, string(body))
	}
	s.Pairs["00168"] = "sh601398"
	if publish() == nil {
		t.Fatal("accepted changed pair")
	}
	s.Pairs["00168"] = "sh600600"
	s.Days[0].CN = 0
	s.Indices["sh000300"][0].Source = "tdx"
	if publish() == nil {
		t.Fatal("accepted other source")
	}
	if p := query("2024-02-08", "600600.SH"); p["price_status"] != "same_day" {
		t.Fatal("partial publication", p)
	}

	runs := map[string]int64{}
	levels := map[string][]domain.DailyBar{}
	for k, s := range map[string]string{"H00300": "csindex", "HSIGTR": "hsi"} {
		run, e := StartIngestRun(ctx, db, s, "daily_ohlcv", nil)
		if e != nil {
			t.Fatal(e)
		}
		runs[s] = run
		levels[k] = []domain.DailyBar{{Source: s, TradeDate: bar.TradeDate, Close: 23}}
	}
	if _, err = PublishReturnLevels(ctx, db, runs, levels, bar.TradeDate, next.TradeDate); err == nil {
		t.Fatal("missing HK open session accepted")
	}
	if _, err = PublishReturnLevels(ctx, db, runs, levels, bar.TradeDate, bar.TradeDate); err != nil {
		t.Fatal(err)
	}
	var n int
	if err = db.QueryRow("SELECT count(*) FROM market.ohlcv_daily WHERE source IN ('csindex','hsi') AND open IS NULL AND volume IS NULL AND close=23").Scan(&n); err != nil || n != 2 {
		t.Fatal(n, err)
	}
}
