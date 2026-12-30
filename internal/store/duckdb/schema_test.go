package duckdb

import (
	"path/filepath"
	"strconv"
	"testing"
)

func TestInitializeCurrentSchemaIsAtomicAndIdempotent(t *testing.T) {
	ctx := t.Context()
	path := filepath.Join(t.TempDir(), "current.duckdb")
	db, err := OpenInitialized(ctx, path)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if err = Initialize(ctx, db); err != nil {
		t.Fatal(err)
	}
	var version, versions, fields, mappings int
	if err = db.QueryRowContext(ctx, `SELECT (SELECT max(version) FROM meta.schema_version),(SELECT count(*) FROM meta.schema_version),(SELECT count(*) FROM fundamental.field),(SELECT count(*) FROM fundamental.provider_field WHERE source='tdx')`).Scan(&version, &versions, &fields, &mappings); err != nil {
		t.Fatal(err)
	}
	if version != SchemaVersion || versions != 1 || fields != 355 || mappings != 500 {
		t.Fatal(version, versions, fields, mappings)
	}
	// 初始化不得修复或覆盖已存在的当前业务内容。
	if _, err = db.ExecContext(ctx, `UPDATE fundamental.provider_field SET value_multiplier=10000 WHERE canonical_field='revenue'`); err != nil {
		t.Fatal(err)
	}
	if err = Initialize(ctx, db); err != nil {
		t.Fatal(err)
	}
	var multiplier float64
	if err = db.QueryRowContext(ctx, `SELECT value_multiplier FROM fundamental.provider_field WHERE canonical_field='revenue'`).Scan(&multiplier); err != nil || multiplier != 10000 {
		t.Fatal(multiplier, err)
	}
	// 序列/模式冲突使初始化失败，事务不得留下部分表或版本。
	broken, err := Open(ctx, filepath.Join(t.TempDir(), "partial.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer broken.Close()
	if _, err = broken.ExecContext(ctx, `CREATE SCHEMA core`); err != nil {
		t.Fatal(err)
	}
	if err = Initialize(ctx, broken); err == nil {
		t.Fatal("conflicting schema accepted")
	}
	var tables int
	if err = broken.QueryRowContext(ctx, `SELECT count(*) FROM duckdb_tables() WHERE database_name=current_database() AND NOT internal`).Scan(&tables); err != nil || tables != 0 {
		t.Fatal(tables, err)
	}
	if v, e := CurrentSchemaVersion(ctx, broken); e != nil || v != 0 {
		t.Fatal(v, e)
	}
}

func TestInitializeRejectsUnsupportedAndUnversionedDatabases(t *testing.T) {
	for _, version := range []int{SchemaVersion - 1, SchemaVersion + 1} {
		t.Run(strconv.Itoa(version), func(t *testing.T) {
			db, err := Open(t.Context(), filepath.Join(t.TempDir(), "old.duckdb"))
			if err != nil {
				t.Fatal(err)
			}
			defer db.Close()
			if _, err = db.ExecContext(t.Context(), `CREATE SCHEMA meta; CREATE TABLE meta.schema_version(version INTEGER,description VARCHAR); INSERT INTO meta.schema_version VALUES (?,'frozen')`, version); err != nil {
				t.Fatal(err)
			}
			if err = Initialize(t.Context(), db); err == nil {
				t.Fatal("unsupported version accepted")
			}
			if got, e := CurrentSchemaVersion(t.Context(), db); e != nil || got != version {
				t.Fatal(got, e)
			}
		})
	}
	db, err := Open(t.Context(), filepath.Join(t.TempDir(), "unversioned.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if _, err = db.ExecContext(t.Context(), `CREATE TABLE keep_evidence(value INTEGER); INSERT INTO keep_evidence VALUES (17)`); err != nil {
		t.Fatal(err)
	}
	if err = Initialize(t.Context(), db); err == nil {
		t.Fatal("nonempty unversioned database accepted")
	}
	var v int
	if err = db.QueryRowContext(t.Context(), `SELECT value FROM keep_evidence`).Scan(&v); err != nil || v != 17 {
		t.Fatal(v, err)
	}
}

func TestUpgradeAdjustedMarginReferences(t *testing.T) {
	db, err := OpenInitialized(t.Context(), filepath.Join(t.TempDir(), "upgrade.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	if _, err = db.Exec(`UPDATE meta.schema_version SET version=54`); err != nil {
		t.Fatal(err)
	}
	if err = UpgradeNativeReferences(t.Context(), db); err != nil {
		t.Fatal(err)
	}
	if v, e := CurrentSchemaVersion(t.Context(), db); e != nil || v != 55 {
		t.Fatal(v, e)
	}
	if err = UpgradeNativeReferences(t.Context(), db); err == nil {
		t.Fatal("repeat upgrade must reject")
	}
}

func TestUpgradeFinancialAvailability(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "availability.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(`ALTER TABLE fundamental.statement_snapshot DROP COLUMN announcement_source;
 ALTER TABLE fundamental.statement_snapshot ALTER COLUMN source_filing_id SET NOT NULL;
 ALTER TABLE fundamental.statement_snapshot ALTER COLUMN announcement_time SET NOT NULL;
 UPDATE meta.schema_version SET version=55;
 INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,source_filing_id,report_period,announcement_time,ingest_run_id,revenue) VALUES(1,1,1,'2025-12-31','2026-03-01',1,123.5)`)
	if err != nil {
		t.Fatal(err)
	}
	if err = UpgradeFinancialAvailability(ctx, db); err != nil {
		t.Fatal(err)
	}
	var value float64
	var source string
	if err = db.QueryRow(`SELECT revenue,announcement_source FROM fundamental.statement_snapshot`).Scan(&value, &source); err != nil || value != 123.5 || source != "cninfo" {
		t.Fatal(value, source, err)
	}
	if err = UpgradeFinancialAvailability(ctx, db); err == nil {
		t.Fatal("repeated migration accepted")
	}
	_, err = db.Exec(`INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,report_period,ingest_run_id,announcement_source,revenue) VALUES(2,1,'2024-12-31',1,'unknown',456)`)
	if err != nil {
		t.Fatal(err)
	}
}
