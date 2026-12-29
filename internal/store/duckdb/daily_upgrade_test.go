package duckdb

import (
	"path/filepath"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
)

const removeDistributions = `DROP MACRO market.fx_rates_for_dates;
ALTER TABLE market.corporate_action DROP COLUMN dividend_components;
ALTER TABLE market.corporate_action DROP COLUMN announcement_date;
ALTER TABLE market.corporate_action DROP COLUMN reported_record_date;
ALTER TABLE market.corporate_action DROP COLUMN record_date;
ALTER TABLE market.corporate_action DROP COLUMN transfer_deadline;
ALTER TABLE market.corporate_action DROP COLUMN payable_date;
ALTER TABLE market.corporate_action DROP COLUMN dividend_status;
ALTER TABLE market.corporate_action DROP COLUMN dividend_fiscal_year;
ALTER TABLE market.corporate_action DROP COLUMN dividend_match;
ALTER TABLE market.corporate_action DROP COLUMN dividend_artifact_id;
ALTER TABLE market.corporate_action DROP COLUMN dividend_index;
ALTER TABLE market.corporate_action DROP COLUMN record_evidence_id;
`

const removeActionTerms = removeDistributions + `ALTER TABLE market.corporate_action DROP COLUMN special_dividend_per_10;
ALTER TABLE market.corporate_action DROP COLUMN distribution_currency;`

const removeMarketModel = removeActionTerms + `DROP VIEW market.tracking_status; DROP VIEW classification.watchlist; DROP VIEW fundamental.report;
DROP TABLE fundamental.report_context;
UPDATE fundamental.field SET unit=replace(unit,'report_currency','CNY') WHERE unit LIKE 'report_currency%'; DELETE FROM fundamental.provider_field WHERE source='futu';
ALTER TABLE market.corporate_action DROP COLUMN source_action_types;
ALTER TABLE market.corporate_action DROP COLUMN description;
ALTER TABLE fundamental.source_record ALTER COLUMN market_marker SET NOT NULL;`

const restoreLegacyDaily = removeMarketModel + `DROP VIEW market.quote_evidence;
	DROP TABLE meta.daily_receipt; DROP SEQUENCE meta.daily_receipt_id_seq;
	DROP TABLE market.ohlcv_archive; DROP TABLE market.ohlcv_daily;` + legacyDailySQL

func TestUpgradeDailyBars(t *testing.T) {
	ctx := t.Context()
	path := filepath.Join(t.TempDir(), "candidate.duckdb")
	db, err := OpenInitialized(ctx, path)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(restoreLegacyDaily + `
		UPDATE meta.schema_version SET version=60;
		INSERT INTO meta.ingest_run(ingest_run_id,source,dataset,status,finished_at) VALUES
			(10,'tdx','daily_ohlcv','completed',now()),
			(11,'tdx','valuation_quote_window','partial',now()),
			(12,'tdx','valuation_quote_window','canceled',now());
		INSERT INTO market.daily_observation(instrument_id,trade_date,close,source,ingest_run_id) VALUES
			(1,'2020-01-02',10,'tdx',10),(1,'2020-01-02',10,'tdx',11),
			(1,'2020-01-03',9,'tdx',11),(1,'2020-01-03',11,'tdx',11),
			(1,'2020-01-03',12,'tdx',12),(2,'2020-01-03',15,'tdx',12);
		INSERT INTO market.ohlcv_daily(instrument_id,trade_date,close,source,ingest_run_id,ingested_at)
			SELECT instrument_id,trade_date,99,source,ingest_run_id,recorded_at
			FROM market.daily_observation WHERE observation_id=1`)
	if err != nil {
		t.Fatal(err)
	}
	if err = UpgradeDailyBars(ctx, db); err == nil {
		t.Fatal("unmatched historical price accepted")
	}
	if _, err = db.Exec(`UPDATE market.ohlcv_daily SET close=10`); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeDailyBars(ctx, db); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeDailyBars(ctx, db); err == nil {
		t.Fatal("repeat conversion accepted")
	}
	if err = UpgradeMarketModel(t.Context(), db); err != nil {
		t.Fatal(err)
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	db, err = OpenInitialized(ctx, path)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	var ok bool
	if err = db.QueryRow(`SELECT count(*)=2 AND sum(close)=21 AND countif(history_synced)=1
		AND (SELECT count(*)=3 FROM market.ohlcv_archive)
		AND (SELECT count(*)=6 AND sum(close)=67 FROM market.quote_evidence)
		AND NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name='daily_observation')
		FROM market.ohlcv_daily`).Scan(&ok); err != nil || !ok {
		t.Fatal("price, receipt, archive or coverage mismatch", err)
	}
	day := time.Date(2020, 1, 3, 0, 0, 0, 0, time.UTC)
	run, err := StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}
	if err = UpsertDailyBarsForRun(ctx, db, run, []domain.DailyBar{{InstrumentID: 1, TradeDate: day, Source: "tdx", Close: 13}}); err != nil {
		t.Fatal(err)
	}
	if err = db.QueryRow(`SELECT count(*)=7 AND max(observation_id)>6 AND sum(close)=80 FROM market.quote_evidence`).Scan(&ok); err != nil || !ok {
		t.Fatal("receipt sequence or prior evidence lost", err)
	}
}

func TestMarketModelReordersDailyAndRejectsUnrepresentableRows(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "prices.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(removeDistributions + `UPDATE meta.schema_version SET version=64;
 ALTER TABLE market.ohlcv_daily RENAME TO old_shape;
 CREATE TABLE market.ohlcv_daily AS SELECT * REPLACE(close::DECIMAL(20,6) AS close) FROM market.old_shape;
 DROP TABLE market.old_shape;
 INSERT INTO market.ohlcv_daily(instrument_id,trade_date,source,close,version_id,history_synced,ingest_run_id,ingested_at)
 VALUES (2,'2026-01-01','futu',5,1,true,1,now()),
 (1,'2026-01-02','tdx',6.123456,2,true,2,now()),
 (1,'2026-01-01','tdx',4,3,false,2,now()),
 (1,'2026-01-01','futu',4,4,true,1,now());`)
	if err != nil {
		t.Fatal(err)
	}
	for _, fix := range []string{"UPDATE market.ohlcv_daily SET instrument_id=3,close=1000000000000 WHERE version_id=4", "DELETE FROM market.ohlcv_daily WHERE version_id=4"} {
		if err = UpgradeMarketModel(ctx, db); err == nil {
			t.Fatal("unsafe daily migration accepted")
		}
		var ok bool
		if err = db.QueryRow("SELECT count(*)=4 AND (SELECT max(version)=64 FROM meta.schema_version) FROM market.ohlcv_daily").Scan(&ok); err != nil || !ok {
			t.Fatal(ok, err)
		}
		if _, err = db.Exec(fix); err != nil {
			t.Fatal(err)
		}
	}
	if err = UpgradeMarketModel(ctx, db); err != nil {
		t.Fatal(err)
	}
	var ok bool
	if err = db.QueryRow(`SELECT list(version_id ORDER BY rowid)=[3,2,1] AND sum(close)=15.123456 AND countif(history_synced)=2 FROM market.ohlcv_daily`).Scan(&ok); err != nil || !ok {
		t.Fatal(ok, err)
	}
}
