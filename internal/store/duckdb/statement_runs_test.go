package duckdb

import (
	"path/filepath"
	"testing"
)

func TestStatementRunUpgradeRetainsEveryFieldRun(t *testing.T) {
	ctx := t.Context()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "lineage.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.ExecContext(ctx, `DROP TABLE fundamental.statement_run;
 CREATE TABLE fundamental.statement_field_run(source_record_id BIGINT,canonical_field VARCHAR,ingest_run_id BIGINT,PRIMARY KEY(source_record_id,canonical_field));
 INSERT INTO fundamental.source_record VALUES(1,1,1,'300866',0,584,'2024-12-31',1);
 INSERT INTO fundamental.statement_field_run VALUES(1,'revenue',2),(1,'net_income',2),(1,'lease_liabilities',3);
 UPDATE meta.schema_version SET version=59`)
	if err != nil {
		t.Fatal(err)
	}
	if err = UpgradeStatementRuns(ctx, db); err != nil {
		t.Fatal(err)
	}
	var groups, fields, versions int
	err = db.QueryRowContext(ctx, `SELECT count(*),sum(len(canonical_fields)),(SELECT max(version) FROM meta.schema_version) FROM fundamental.statement_run`).Scan(&groups, &fields, &versions)
	if err != nil || groups != 2 || fields != 3 || versions != SchemaVersion {
		t.Fatal(groups, fields, versions, err)
	}
	if err = UpgradeStatementRuns(ctx, db); err == nil {
		t.Fatal("non-schema59 upgrade accepted")
	}
}
