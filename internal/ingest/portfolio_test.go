package ingest

import (
	"path/filepath"
	"strings"
	"testing"
	"time"

	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

func TestPortfolioRequiresPublishedArtifacts(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	t.Setenv("ALPHALAKE_WORKSPACE", root)
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(root, "market.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	date := time.Date(2024, 1, 3, 0, 0, 0, 0, time.UTC)
	if _, err = SyncPortfolioMarket(ctx, db, root, date, false, true); err == nil || !strings.Contains(err.Error(), "requires a published list") {
		t.Fatal(err)
	}
	if err = duckstore.SetCheckpoint(ctx, db, "public", "portfolio_market", "current", `{"through":"2024-01-03"}`); err != nil {
		t.Fatal(err)
	}
	if _, err = SyncPortfolioMarket(ctx, db, root, date, true, true); err == nil {
		t.Fatal("mixed online and offline modes")
	}
	if _, err = SyncPortfolioMarket(ctx, db, root, date.AddDate(0, 0, -1), false, false); err == nil {
		t.Fatal("cutoff regression")
	}
	if _, err = SyncPortfolioMarket(ctx, db, root, date, true, false); err == nil || !strings.Contains(err.Error(), "verify artifact") {
		t.Fatal(err)
	}
	var failures int
	if err = db.QueryRow("SELECT count(*) FROM meta.ingest_run WHERE status='failed'").Scan(&failures); err != nil || failures != 1 {
		t.Fatal(failures, err)
	}
}
