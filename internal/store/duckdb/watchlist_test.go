package duckdb

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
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
		members = append(members, map[string]any{"ticker": fmt.Sprintf("SZSE:%06d", i), "instrument_id": i, "pool": tier})
	}
	save := func() {
		write("derived/coverage-universe/current.json", map[string]any{"frozen_at": frozen, "coverage_file": "coverage.json", "scope_file": "scope.json",
			"coverage_sha256": write("coverage.json", map[string]any{"frozen_at": frozen, "formal": members, "reserve": []string{"SZSE:999999"}}),
			"scope_sha256":    write("scope.json", members)})
	}
	save()
	if err = ImportCoverageWatchlist(ctx, db); err != nil {
		t.Fatal(err)
	}
	write("scope.json", members[:499])
	if err = ImportCoverageWatchlist(ctx, db); err == nil {
		t.Fatal("tampered scope accepted")
	}
	members[0]["instrument_id"] = 500
	save()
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
