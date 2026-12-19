package duckdb

import (
	"path/filepath"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
)

func TestGuidanceScopeRetainsClosedIdentifierWithoutAssigningNewAnnouncements(t *testing.T) {
	db, err := OpenInitialized(t.Context(), filepath.Join(t.TempDir(), "guidance.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	id, err := UpsertInstrument(t.Context(), db,
		domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY", Name: "历史身份测试"},
		domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sz000016"})
	if err != nil {
		t.Fatal(err)
	}
	at := time.Date(2026, 10, 26, 0, 0, 0, 0, time.UTC)
	if err = ValidateGuidanceScope(t.Context(), db, []string{"SZSE:000016"}, at); err != nil {
		t.Fatal(err)
	}
	if _, err = db.Exec(`UPDATE core.instrument_identifier SET valid_to='2026-10-25' WHERE instrument_id=?`, id); err != nil {
		t.Fatal(err)
	}
	if err = ValidateGuidanceScope(t.Context(), db, []string{"SZSE:000016"}, at); err != nil {
		t.Fatal("closed source identifier blocked the retained scope:", err)
	}
	observations := []domain.EarningsGuidance{
		{ProviderCode: "000016", ExchangeMIC: "XSHE", AnnouncementDate: "2026-10-24"},
		{ProviderCode: "000016", ExchangeMIC: "XSHE", AnnouncementDate: "2026-10-26"},
	}
	if err = ResolveGuidanceIdentities(t.Context(), db, observations, at); err != nil {
		t.Fatal(err)
	}
	if observations[0].InstrumentID == nil || *observations[0].InstrumentID != id || observations[1].InstrumentID != nil || observations[1].IdentityStatus != "pending" {
		t.Fatal("scope validation changed announcement identity boundaries:", observations)
	}
	for _, scope := range [][]string{{"SHSE:000016"}, {"SZSE:000017"}, {"SZSE:000016", "SZSE:000016"}} {
		if err = ValidateGuidanceScope(t.Context(), db, scope, at); err == nil {
			t.Fatal("invalid or unknown scope accepted:", scope)
		}
	}
	if _, err = db.Exec(`UPDATE core.instrument_identifier SET valid_from='2026-10-27',valid_to=NULL WHERE instrument_id=?`, id); err != nil {
		t.Fatal(err)
	}
	if err = ValidateGuidanceScope(t.Context(), db, []string{"SZSE:000016"}, at); err == nil {
		t.Fatal("future identity accepted")
	}
	other, err := UpsertInstrument(t.Context(), db,
		domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY", Name: "另一历史身份"},
		domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sz000018"})
	if err != nil {
		t.Fatal(err)
	}
	if _, err = db.Exec(`UPDATE core.instrument_identifier SET valid_from='2026-01-01',valid_to='2026-10-25' WHERE instrument_id=?`, id); err != nil {
		t.Fatal(err)
	}
	if _, err = db.Exec(`UPDATE core.instrument_identifier SET identifier_value='sz000016',valid_from='2025-01-01',valid_to='2026-01-01' WHERE instrument_id=?`, other); err != nil {
		t.Fatal(err)
	}
	if err = ValidateGuidanceScope(t.Context(), db, []string{"SZSE:000016"}, at); err == nil {
		t.Fatal("ambiguous historical identity accepted")
	}
}

func TestUpgradeEarningsGuidancePreservesFinancialFacts(t *testing.T) {
	path := filepath.Join(t.TempDir(), "upgrade.duckdb")
	db, err := OpenInitialized(t.Context(), path)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { db.Close() }()
	if _, err = db.Exec(`DROP VIEW fundamental.current_earnings_guidance; DROP TABLE fundamental.earnings_guidance_relation; DROP TABLE fundamental.earnings_guidance_observation; UPDATE meta.schema_version SET version=57; INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,report_period,ingest_run_id,revenue) VALUES(1,1,'2026-06-30',1,123.5)`); err != nil {
		t.Fatal(err)
	}
	if err = Initialize(t.Context(), db); err == nil {
		t.Fatal("old database silently accepted")
	}
	if err = UpgradeEarningsGuidance(t.Context(), db); err != nil {
		t.Fatal(err)
	}
	if version, err := CurrentSchemaVersion(t.Context(), db); err != nil || version != 58 {
		t.Fatal(version, err)
	}
	var value float64
	if err = db.QueryRow(`SELECT revenue FROM fundamental.statement_snapshot`).Scan(&value); err != nil || value != 123.5 {
		t.Fatal(value, err)
	}
	if err = UpgradeEarningsGuidance(t.Context(), db); err == nil {
		t.Fatal("repeat upgrade accepted")
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	// The one-time historical converter ends at schema58; inspect its output without pretending it is the current schema.
	db, err = Open(t.Context(), path)
	if err != nil {
		t.Fatal(err)
	}
	if err = db.QueryRow(`SELECT revenue FROM fundamental.statement_snapshot`).Scan(&value); err != nil || value != 123.5 {
		t.Fatal(value, err)
	}
}

func TestGuidanceViewProjectsIDsBeforeExpandingWideReceipts(t *testing.T) {
	db, err := OpenInitialized(t.Context(), filepath.Join(t.TempDir(), "receipts.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	// Each checkpoint carries a large security scope that must not expand per observation.
	_, err = db.Exec(`INSERT INTO meta.checkpoint(source,dataset,checkpoint_key,checkpoint_value)
 SELECT 'cninfo','earnings_guidance',i::VARCHAR,
 to_json(struct_pack(run_id:=i,observed_at:='2026-10-01T00:00:00Z',scope:=repeat('x',80000),observation_ids:=range(160)))
 FROM range(35) t(i)`)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = db.Exec("SET memory_limit='128MiB'"); err != nil {
		t.Fatal(err)
	}
	var n int
	if err = db.QueryRow("SELECT count(*) FROM fundamental.current_earnings_guidance").Scan(&n); err != nil || n != 0 {
		t.Fatal(n, err)
	}
}
