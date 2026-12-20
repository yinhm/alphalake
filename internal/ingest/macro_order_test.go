package ingest

import (
	store "github.com/yinhm/alphalake/internal/store/duckdb"
	"testing"
)

func TestReinterpretedMacroKeepsLatestOfficialArchive(t *testing.T) {
	db, err := store.Open(t.Context(), ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	_, err = db.Exec(`CREATE SCHEMA meta;
 CREATE TABLE meta.dataset_release AS SELECT * FROM (VALUES
 ('nbs','macro_cpi_v1',1,NULL::TIMESTAMPTZ,'2026-11-30',1),
 ('nbs','macro_cpi_v1',2,NULL,'2026-09-30',2)) t(source,dataset,release_id,source_published_at,source_version,recorded_at);
 CREATE TABLE meta.dataset_release_artifact AS SELECT release_id,release_id artifact_id,'data' AS role FROM meta.dataset_release;
 CREATE TABLE meta.artifact AS SELECT artifact_id,'official' AS source_locator FROM meta.dataset_release_artifact;`)
	if err != nil {
		t.Fatal(err)
	}
	id, _, err := publishedReference(t.Context(), db, "nbs", "macro_cpi_v1")
	if err != nil || id != 1 {
		t.Fatal(id, err)
	}
}
