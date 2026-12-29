package duckdb

import (
	"context"
	"path/filepath"
	"testing"
)

func TestReadOperationalStatusReportsDatabaseState(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "status.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()

	if err := SetCheckpoint(ctx, db, "tdx", "daily_ohlcv", "retry:sh600519", "2026-09-03"); err != nil {
		t.Fatal(err)
	}
	runID, err := StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := FinishIngestRun(ctx, db, runID, IngestRunCompleted, nil, nil); err != nil {
		t.Fatal(err)
	}
	if _, err := db.ExecContext(ctx, `
		INSERT INTO core.instrument(instrument_id,instrument_type,exchange_mic,currency) VALUES (1,'equity','XSHE','CNY'),(2,'equity','XBSE','CNY');
 INSERT INTO market.ohlcv_daily(instrument_id,trade_date,close,source,ingest_run_id,version_id,history_synced) VALUES(1,'2025-09-01',3,'tdx',1,1,false),(1,'2025-09-02',0,'tdx',1,2,false);
 INSERT INTO meta.daily_receipt(observation_id,version_id,ingest_run_id) VALUES(1,1,1),(2,2,1);
 INSERT INTO fundamental.source_record VALUES (1,1,1,'000001',1,1,'2026-06-30',1),(2,2,1,'000001',1,1,'2026-06-30',1),(3,3,1,'900000',1,1,'2026-09-30',2);
 INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,report_period,ingest_run_id,revenue) VALUES(1,1,'2026-06-30',1,0);
 INSERT INTO meta.validation_result (
			source, dataset, rule_code, severity, passed, details
		) VALUES ('tdx', 'daily_ohlcv', 'test.rule', 'error', false, 'test')
	`); err != nil {
		t.Fatal(err)
	}

	status, err := ReadOperationalStatus(ctx, db, 5)
	if err != nil {
		t.Fatal(err)
	}
	if status.SchemaVersion != status.LatestSchemaVersion || status.SchemaVersion != SchemaVersion {
		t.Fatalf("schema versions = %d/%d, want %d/%d", status.SchemaVersion, status.LatestSchemaVersion, SchemaVersion, SchemaVersion)
	}
	if status.Financial != (FinancialCoverage{"2026-06-30", 1, 1}) || status.LatestQuote != "2025-09-01" || status.LatestDaily != "" {
		t.Fatal(status)
	}
	if status.ValidationFailures != 1 || status.Checkpoints != 1 {
		t.Fatalf("validation/checkpoints = %d/%d, want 1/1", status.ValidationFailures, status.Checkpoints)
	}
	if len(status.RecentRuns) != 1 || status.RecentRuns[0].RunID != runID || status.RecentRuns[0].Status != IngestRunCompleted {
		t.Fatalf("recent runs = %#v", status.RecentRuns)
	}
	if status.RecentRuns[0].FinishedAt == nil {
		t.Fatal("expected finished timestamp")
	}
}

func TestReadOperationalStatusDoesNotInitializeDatabase(t *testing.T) {
	ctx := context.Background()
	db, err := Open(ctx, filepath.Join(t.TempDir(), "empty.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()

	status, err := ReadOperationalStatus(ctx, db, 5)
	if err != nil {
		t.Fatal(err)
	}
	if status.SchemaVersion != 0 || status.LatestSchemaVersion != SchemaVersion {
		t.Fatalf("schema versions = %d/%d, want 0/%d", status.SchemaVersion, status.LatestSchemaVersion, SchemaVersion)
	}
	if len(status.RecentRuns) != 0 {
		t.Fatalf("recent runs = %#v, want none", status.RecentRuns)
	}

	if _, err := ReadOperationalStatus(ctx, db, -1); err == nil {
		t.Fatal("expected negative limit error")
	}
}
