package main

import (
	"crypto/sha256"
	store "github.com/yinhm/alphalake/internal/store/duckdb"
	"os"
	"path/filepath"
	"testing"
)

func TestCapitalHistoryCopyKeepsSourceAndRejectsOverwrite(t *testing.T) {
	ctx := t.Context()
	dir := t.TempDir()
	t.Setenv("ALPHALAKE_WORKSPACE", dir)
	source := filepath.Join(dir, "source.duckdb")
	output := filepath.Join(dir, "candidate.duckdb")
	db, err := store.OpenInitialized(ctx, source)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.ExecContext(ctx, `DELETE FROM fundamental.provider_field WHERE notes LIKE 'official-capital-history-v1;%'; DELETE FROM fundamental.statement_field WHERE notes LIKE 'official-capital-history-v1;%'`)
	if err != nil {
		t.Fatal(err)
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	digest := func(p string) [32]byte {
		t.Helper()
		b, e := os.ReadFile(p)
		if e != nil {
			t.Fatal(e)
		}
		return sha256.Sum256(b)
	}
	before := digest(source)
	if err = runDatabaseCopy(ctx, "extend-financial-history", []string{source, output}); err != nil {
		t.Fatal(err)
	}
	if digest(source) != before {
		t.Fatal("source mutated")
	}
	db, err = store.OpenReadOnly(ctx, output)
	if err != nil {
		t.Fatal(err)
	}
	var count int
	if err = db.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.statement_field WHERE notes LIKE 'official-capital-history-v1;%'`).Scan(&count); err != nil || count != 27 {
		t.Fatal(count, err)
	}
	db.Close()
	candidateHash := digest(output)
	if err = runDatabaseCopy(ctx, "extend-financial-history", []string{source, output}); err == nil {
		t.Fatal("existing output overwritten")
	}
	if digest(output) != candidateHash || digest(source) != before {
		t.Fatal("overwrite failure mutated files")
	}
	if err = runDatabaseCopy(ctx, "extend-financial-history", []string{source, source}); err == nil {
		t.Fatal("source overwrite accepted")
	}
}

func TestKeepSmallerHistoryCopy(t *testing.T) {
	dir := t.TempDir()
	original, compact := filepath.Join(dir, "original"), filepath.Join(dir, "copy")
	for _, test := range []struct{ copy, want string }{{"longer", "old"}, {"new", "old"}, {"ok", "ok"}} {
		if err := os.WriteFile(original, []byte("old"), 0600); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(compact, []byte(test.copy), 0600); err != nil {
			t.Fatal(err)
		}
		if err := keepSmallerHistoryCopy(original, compact); err != nil {
			t.Fatal(err)
		}
		if data, err := os.ReadFile(original); err != nil || string(data) != test.want {
			t.Fatal(string(data), err)
		}
		if _, err := os.Stat(compact); !os.IsNotExist(err) {
			t.Fatal(err)
		}
	}
}

func TestCompactDatabaseReordersDailyOnlyOnNewCopy(t *testing.T) {
	ctx := t.Context()
	dir := t.TempDir()
	source := filepath.Join(dir, "source.duckdb")
	target := filepath.Join(dir, "candidate.duckdb")
	db, err := store.OpenInitialized(ctx, source)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO market.ohlcv_daily(instrument_id,trade_date,source,version_id,history_synced,ingest_run_id)
 VALUES (2,'2026-09-01','tdx',1,true,1),(1,'2026-09-02','futu',2,true,1),(1,'2026-09-01','futu',3,false,1)`)
	if err != nil {
		t.Fatal(err)
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	if err = runDatabaseCopy(ctx, "compact-database", []string{source, target}); err != nil {
		t.Fatal(err)
	}
	for path, want := range map[string]string{source: "[1, 2, 3]", target: "[3, 2, 1]"} {
		copy, e := store.OpenReadOnly(ctx, path)
		if e != nil {
			t.Fatal(e)
		}
		var got string
		e = copy.QueryRow("SELECT list(version_id ORDER BY rowid)::VARCHAR FROM market.ohlcv_daily").Scan(&got)
		copy.Close()
		if e != nil || got != want {
			t.Fatal(e, got, want)
		}
	}
	if err = runDatabaseCopy(ctx, "compact-database", []string{source, target}); err == nil {
		t.Fatal("overwrote existing candidate")
	}
}
