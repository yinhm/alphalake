package duckdb

import (
	"path/filepath"
	"testing"
)

func TestCompactFinancialCopyRetainsSequencesMacrosAndData(t *testing.T) {
	ctx := t.Context()
	dir := t.TempDir()
	source, target := filepath.Join(dir, "source.duckdb"), filepath.Join(dir, "compact.duckdb")
	db, err := OpenInitialized(ctx, source)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.ExecContext(ctx, `CREATE SEQUENCE core.copy_test_seq START 17; SELECT nextval('core.copy_test_seq'); INSERT INTO fundamental.statement_run VALUES(7,3,['revenue','net_income']); CREATE TABLE core.copy_parent(id INTEGER PRIMARY KEY); CREATE TABLE core.copy_child(parent_id INTEGER REFERENCES core.copy_parent(id)); INSERT INTO core.copy_parent VALUES(17); INSERT INTO core.copy_child VALUES(17)`)
	if err != nil {
		t.Fatal(err)
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	if err = CompactFinancialCopy(ctx, source, target); err != nil {
		t.Fatal(err)
	}
	copy, err := OpenInitialized(ctx, target)
	if err != nil {
		t.Fatal(err)
	}
	defer copy.Close()
	var n int
	if err = copy.QueryRowContext(ctx, `SELECT nextval('core.copy_test_seq')`).Scan(&n); err != nil || n != 18 {
		t.Fatal(n, err)
	}
	if err = copy.QueryRowContext(ctx, `SELECT sum(len(canonical_fields)) FROM fundamental.statement_run`).Scan(&n); err != nil || n != 2 {
		t.Fatal(n, err)
	}
	if err = copy.QueryRowContext(ctx, `SELECT parent_id FROM core.copy_child`).Scan(&n); err != nil || n != 17 {
		t.Fatal(n, err)
	}
	if err = copy.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.financial_observations(NULL,NULL,NULL,NULL)`).Scan(&n); err != nil || n != 0 {
		t.Fatal(n, err)
	}
	if err = CompactFinancialCopy(ctx, source, target); err == nil {
		t.Fatal("existing compact target overwritten")
	}
}
