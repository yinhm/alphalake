package artifact

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"path/filepath"
	"testing"
	"time"

	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

func TestPersistIsContentAddressedAndIdempotent(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "artifact.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	root := filepath.Join(t.TempDir(), "raw")
	content := []byte("gpcw20260630.zip bytes")
	fetched := time.Date(2026, 9, 4, 12, 0, 0, 0, time.UTC)
	input := Input{
		Source: "tdx", Dataset: "professional_financial",
		SourceLocator: "tdxfin/gpcw20260630.zip", FetchedAt: fetched,
		MediaType: "application/zip", ParserVersion: "gpcw-v1", Content: content,
	}
	first, err := Persist(ctx, db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	second, err := Persist(ctx, db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	if first.ArtifactID <= 0 || first.ArtifactID != second.ArtifactID {
		t.Fatalf("artifact IDs=%d/%d, want stable positive ID", first.ArtifactID, second.ArtifactID)
	}
	sum := sha256.Sum256(content)
	wantSHA := hex.EncodeToString(sum[:])
	if first.SHA256 != wantSHA || filepath.Ext(first.LocalPath) != ".zip" {
		t.Fatalf("stored=%#v", first)
	}
	got, err := os.ReadFile(Resolve(root, first))
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != string(content) {
		t.Fatalf("artifact bytes=%q", got)
	}
	var rows int
	if err := db.QueryRowContext(ctx, `SELECT count(*) FROM meta.artifact WHERE source='tdx' AND dataset='professional_financial'`).Scan(&rows); err != nil {
		t.Fatal(err)
	}
	if rows != 1 {
		t.Fatalf("artifact rows=%d, want 1", rows)
	}
}

func TestPersistSameBytesDifferentLocatorKeepsLineageRows(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "artifact-lineage.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	root := filepath.Join(t.TempDir(), "raw")
	base := Input{Source: "tdx", Dataset: "professional_financial", FetchedAt: time.Now(), Content: []byte("same")}
	base.SourceLocator = "tdxfin/a.zip"
	a, err := Persist(ctx, db, root, base)
	if err != nil {
		t.Fatal(err)
	}
	base.SourceLocator = "tdxfin/b.zip"
	b, err := Persist(ctx, db, root, base)
	if err != nil {
		t.Fatal(err)
	}
	if a.SHA256 != b.SHA256 || a.LocalPath != b.LocalPath || a.ArtifactID == b.ArtifactID {
		t.Fatalf("a=%#v b=%#v", a, b)
	}
}

func TestPersistRepairsCorruptContentAddressedFile(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "artifact-repair.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	root := filepath.Join(t.TempDir(), "raw")
	input := Input{
		Source: "tdx", Dataset: "professional_financial", SourceLocator: "tdxfin/a.zip",
		FetchedAt: time.Now(), Content: []byte("verified provider bytes"),
	}
	stored, err := Persist(ctx, db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	path := Resolve(root, stored)
	if err := os.WriteFile(path, []byte("corrupt"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadVersions(ctx, db, root, "tdx", "professional_financial", "tdxfin/a.zip", 1); err == nil {
		t.Fatal("strict load unexpectedly accepted corrupt artifact")
	}

	repaired, err := Persist(ctx, db, root, input)
	if err != nil {
		t.Fatalf("Persist() repair error = %v", err)
	}
	if repaired.ArtifactID != stored.ArtifactID {
		t.Fatalf("repair artifact ID=%d, want original %d", repaired.ArtifactID, stored.ArtifactID)
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != string(input.Content) {
		t.Fatalf("repaired bytes=%q, want %q", got, input.Content)
	}
}

func TestLoadHealthyVersionsSkipsCorruptRetainedRevision(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "artifact-healthy.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	root := filepath.Join(t.TempDir(), "raw")
	base := Input{Source: "tdx", Dataset: "professional_financial", SourceLocator: "tdxfin/a.zip", FetchedAt: time.Now()}
	base.Content = []byte("old")
	old, err := Persist(ctx, db, root, base)
	if err != nil {
		t.Fatal(err)
	}
	base.FetchedAt = base.FetchedAt.Add(time.Minute)
	base.Content = []byte("new")
	newer, err := Persist(ctx, db, root, base)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(Resolve(root, old), []byte("broken-old"), 0o644); err != nil {
		t.Fatal(err)
	}

	versions, failures, err := LoadHealthyVersions(ctx, db, root, "tdx", "professional_financial", "tdxfin/a.zip", 0)
	if err != nil {
		t.Fatal(err)
	}
	if len(failures) != 1 || len(versions) != 1 {
		t.Fatalf("healthy/failures=%d/%d, want 1/1", len(versions), len(failures))
	}
	if versions[0].Stored.ArtifactID != newer.ArtifactID || string(versions[0].Content) != "new" {
		t.Fatalf("healthy version=%#v", versions[0])
	}
}

func TestSafeSegmentCannotTraverseDirectories(t *testing.T) {
	for _, input := range []string{"", ".", "..", " ../.. ", "/tmp/raw", "tdx"} {
		segment := safeSegment(input)
		if !filepath.IsLocal(segment) || filepath.Base(segment) != segment || segment == "." {
			t.Fatalf("unsafe segment %q for %q", segment, input)
		}
	}
}

func TestDamodaranFilesAreFlatAndVersionsRemainDistinct(t *testing.T) {
	ctx := context.Background()
	root := t.TempDir()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(root, "main.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	input := Input{Source: "damodaran", Dataset: "industry_beta", SourceLocator: "https://pages.stern.nyu.edu/~adamodar/pc/datasets/betaGlobal.xls", FetchedAt: time.Now(), Content: []byte("first")}
	first, err := Persist(ctx, db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	input.Content = []byte("second")
	second, err := Persist(ctx, db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Dir(first.LocalPath) != "damodaran" || first.LocalPath == second.LocalPath {
		t.Fatal(first, second)
	}
	b, err := os.ReadFile(Resolve(root, first))
	if err != nil || string(b) != "first" {
		t.Fatal(string(b), err)
	}
}

func TestPersistEastmoneyGuidanceLayout(t *testing.T) {
	db, err := duckstore.OpenInitialized(t.Context(), filepath.Join(t.TempDir(), "guidance.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	root := t.TempDir()
	input := Input{Source: "eastmoney", Dataset: "earnings_guidance", SourceLocator: "https://datacenter-web.eastmoney.com/api/data/v1/get?filter=%28REPORT_DATE%3D%272026-09-30%27%29&pageNumber=2", FetchedAt: time.Now(), Content: []byte(`{"success":true}`)}
	first, err := Persist(t.Context(), db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Dir(first.LocalPath) != "eastmoney" || filepath.Base(first.LocalPath) != "earnings-guidance-2026-09-30-p2-"+first.SHA256[:12]+".json" {
		t.Fatal(first)
	}
	second, err := Persist(t.Context(), db, root, input)
	if err != nil || first.ArtifactID != second.ArtifactID {
		t.Fatal(second, err)
	}
	if _, raw, err := LoadByID(t.Context(), db, root, first.ArtifactID); err != nil || string(raw) != string(input.Content) {
		t.Fatal(string(raw), err)
	}
	input.Dataset = "other_dataset"
	other, err := Persist(t.Context(), db, root, input)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Dir(other.LocalPath) != filepath.Join("eastmoney", "objects", other.SHA256[:2]) {
		t.Fatal("guidance layout changed another dataset", other)
	}
}

func TestPortfolioJSONPaths(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(root, "archive.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	for _, tc := range []struct{ source, dataset, query, name string }{
		{"eastmoney", "ah_pairs", "pn=3", "ah-pairs-p3"},
		{"tencent", "benchmark_daily", "param=hkHSI,day,2026-01-01,2026-12-29,640,", "hkHSI_day_2026-01-01_2026-12-29_640_"},
	} {
		item, err := Persist(ctx, db, root, Input{Source: tc.source, Dataset: tc.dataset, SourceLocator: "https://example.org/?" + tc.query, Content: []byte("{}"), FetchedAt: time.Now()})
		if err != nil {
			t.Fatal(err)
		}
		if item.LocalPath != tc.source+"/"+tc.name+"-"+item.SHA256[:12]+".json" {
			t.Fatal(item)
		}
	}
}
