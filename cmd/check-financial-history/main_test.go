package main

import (
	"path/filepath"
	"testing"

	store "github.com/yinhm/alphalake/internal/store/duckdb"
)

func TestCompareKeepsZerosAndRejectsChangedOrMissingValues(t *testing.T) {
	ctx := t.Context()
	db, err := store.Open(ctx, filepath.Join(t.TempDir(), "candidate.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	_, err = db.ExecContext(ctx, `CREATE SCHEMA fundamental; CREATE TABLE fundamental.field(canonical_field VARCHAR,unit VARCHAR,value_kind VARCHAR,period_basis VARCHAR);
 INSERT INTO fundamental.field VALUES('revenue','CNY','amount','ytd');
 CREATE TABLE fundamental.statement_snapshot(source_record_id BIGINT,instrument_id BIGINT,report_period DATE,revenue DECIMAL(38,10));
 INSERT INTO fundamental.statement_snapshot VALUES(1,10,'2020-12-31',0),(2,20,'2020-12-31',12);
 ATTACH ':memory:' AS previous; CREATE SCHEMA previous.fundamental;
 CREATE TABLE previous.fundamental.field AS SELECT * FROM fundamental.field;
 CREATE TABLE previous.fundamental.statement_snapshot AS SELECT * FROM fundamental.statement_snapshot;
 INSERT INTO fundamental.statement_snapshot VALUES(3,30,'2020-12-31',7)`)
	if err != nil {
		t.Fatal(err)
	}
	result, err := compare(ctx, db)
	if err != nil || len(result) != 1 || result[0].Retained != 2 || result[0].Added != 1 {
		t.Fatal(result, err)
	}
	if _, err = db.ExecContext(ctx, `UPDATE previous.fundamental.field SET unit='USD'`); err != nil {
		t.Fatal(err)
	}
	if _, err = compare(ctx, db); err == nil {
		t.Fatal("changed financial semantics accepted")
	}
	if _, err = db.ExecContext(ctx, `UPDATE previous.fundamental.field SET unit='CNY'`); err != nil {
		t.Fatal(err)
	}
	for _, change := range []string{`UPDATE fundamental.statement_snapshot SET revenue=NULL WHERE source_record_id=1`, `DELETE FROM fundamental.statement_snapshot WHERE source_record_id=2`} {
		_, err = db.ExecContext(ctx, change)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = compare(ctx, db); err == nil {
			t.Fatal("retained source change accepted", change)
		}
		if _, err = db.ExecContext(ctx, `UPDATE fundamental.statement_snapshot SET revenue=0 WHERE source_record_id=1`); err != nil {
			t.Fatal(err)
		}
	}
}
