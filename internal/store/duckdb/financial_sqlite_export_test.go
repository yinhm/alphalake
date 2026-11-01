package duckdb

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"github.com/yinhm/alphalake/internal/domain"
	"math"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestFinancialSQLiteIndustryOrderIsStable(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "industries.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	symbols := []string{}
	for i := 0; i < 16; i++ {
		symbol := fmt.Sprintf("sz%06d", 300000+i)
		_, err = UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: symbol})
		if err != nil {
			t.Fatal(err)
		}
		symbols = append(symbols, symbol)
	}
	snapshot := classificationSnapshot(symbols...)
	snapshot.Taxonomy.Code, snapshot.Taxonomy.Type = "tdx_shenwan_industry", "industry"
	snapshot.Nodes[0].Taxonomy = snapshot.Taxonomy
	snapshot.Nodes[0].SourceNodeCode = "X000101"
	snapshot.Nodes[0].ParentNodeCode = "X00"
	snapshot.Nodes[0].Level = 3
	snapshot.Nodes = append(snapshot.Nodes, domain.ClassificationNodeObservation{Taxonomy: snapshot.Taxonomy, SourceNodeCode: "X00", Name: "测试一级", Level: 1})
	run, err := StartIngestRun(ctx, db, "tdx", "classification_industry", nil)
	if err != nil {
		t.Fatal(err)
	}
	seen := time.Now().Add(-time.Hour)
	if _, err = ApplyClassificationSnapshotForRun(ctx, db, run, seen, seen, snapshot); err != nil {
		t.Fatal(err)
	}
	if err = FinishIngestRun(ctx, db, run, IngestRunCompleted, nil, nil); err != nil {
		t.Fatal(err)
	}
	period, cutoff := time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC), time.Now().Add(time.Minute)
	var previous []byte
	for i := 0; i < 2; i++ {
		dir := filepath.Join(t.TempDir(), "rows")
		if err = ExportFinancialSQLiteRows(ctx, db, dir, nil, []string{"total_shares"}, period, period, cutoff, nil, nil); err != nil {
			t.Fatal(err)
		}
		raw, err := os.ReadFile(filepath.Join(dir, "industries.jsonl"))
		if err != nil {
			t.Fatal(err)
		}
		lines := bytes.Split(bytes.TrimSpace(raw), []byte("\n"))
		if len(lines) != len(symbols) {
			t.Fatalf("industry rows %d", len(lines))
		}
		var last int64
		for _, line := range lines {
			var row struct {
				InstrumentID int64 `json:"instrument_id"`
			}
			if err = json.Unmarshal(line, &row); err != nil {
				t.Fatal(err)
			}
			if row.InstrumentID <= last {
				t.Fatal("industry rows are not sorted")
			}
			last = row.InstrumentID
		}
		if i > 0 && !bytes.Equal(previous, raw) {
			t.Fatal("unchanged industry export differs")
		}
		previous = raw
		nodes, err := os.ReadFile(filepath.Join(dir, "industry_nodes.jsonl"))
		if err != nil {
			t.Fatal(err)
		}
		var parentID int64
		var child struct {
			ParentID int64 `json:"parent_node_id"`
			Level    int   `json:"level"`
		}
		for _, line := range bytes.Split(bytes.TrimSpace(nodes), []byte("\n")) {
			var node struct {
				ID       int64  `json:"node_id"`
				Code     string `json:"node_code"`
				ParentID int64  `json:"parent_node_id"`
				Level    int    `json:"level"`
			}
			if err = json.Unmarshal(line, &node); err != nil {
				t.Fatal(err)
			}
			if node.Code == "X00" {
				parentID = node.ID
			}
			if node.Code == "X000101" {
				child.ParentID, child.Level = node.ParentID, node.Level
			}
		}
		if parentID == 0 || child.ParentID != parentID || child.Level != 3 {
			t.Fatalf("hierarchy lost: parent=%d child=%+v", parentID, child)
		}
	}
}

func TestFinancialSQLiteMarketQuoteBoundary(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "db.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	id, err := UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sz300866"})
	if err != nil {
		t.Fatal(err)
	}
	day := time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC)
	quoteDay := domain.CompletedMarketDate(time.Now()).AddDate(0, 0, -1)
	run, err := StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}
	if err = UpsertDailyBarsForRun(ctx, db, run, []domain.DailyBar{{InstrumentID: id, TradeDate: quoteDay, Open: 10, High: 11, Low: 9, Close: 10, Volume: 100, Amount: 1000, Source: "tdx"}}); err != nil {
		t.Fatal(err)
	}
	if err = FinishIngestRun(ctx, db, run, IngestRunCompleted, nil, nil); err != nil {
		t.Fatal(err)
	}
	read := func() map[string]any {
		t.Helper()
		dir := filepath.Join(t.TempDir(), "rows")
		if err := ExportFinancialSQLiteRows(ctx, db, dir, []string{"300866"}, []string{"total_shares"}, day, day, time.Now(), nil, nil); err != nil {
			t.Fatal(err)
		}
		raw, err := os.ReadFile(filepath.Join(dir, "companies.jsonl"))
		if err != nil {
			t.Fatal(err)
		}
		var row map[string]any
		if err = json.Unmarshal(raw, &row); err != nil {
			t.Fatal(err)
		}
		return row
	}
	quote := read()["quote"].(map[string]any)
	if quote["close"] != "10.000000" || quote["trade_date"] != quoteDay.Format("2006-01-02") {
		t.Fatal("quote lost")
	}
	if _, err = db.ExecContext(ctx, `UPDATE meta.ingest_run SET started_at=? WHERE ingest_run_id=?`, quoteDay, run); err != nil {
		t.Fatal(err)
	}
	if read()["quote"] != nil {
		t.Fatal("intraday capture accepted")
	}
	var start string
	if err = db.QueryRowContext(ctx, `SELECT CAST(valid_from AS VARCHAR) FROM fundamental.provider_field WHERE canonical_field='research_and_development_expense'`).Scan(&start); err != nil || start != "1900-01-01" {
		t.Fatal("sample date still blocks historical RD", start, err)
	}
}

func TestHistoricalResearchExpenseNotLimitedByReviewDate(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "rd.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	period := time.Date(2020, 12, 31, 0, 0, 0, 0, time.UTC)
	_, err = db.ExecContext(ctx, `INSERT INTO fundamental.filing(filing_id,instrument_id,source,source_filing_id,report_period,announcement_time,filing_type) VALUES(1,1,'cninfo','rd-history',?,?,'annual')`, period, period.AddDate(0, 3, 1))
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.ExecContext(ctx, `INSERT INTO fundamental.provider_filing_link(provider_source,provider_revision_key,provider_artifact_id,provider_code,report_period,instrument_id,filing_id,status,linker_version) VALUES('tdx','revision',1,'300866',?,1,1,'linked','test')`, period)
	if err != nil {
		t.Fatal(err)
	}
	fields, err := LoadSnapshotFields(ctx, db)
	if err != nil {
		t.Fatal(err)
	}
	r := domain.ProviderFinancialRecord{InstrumentID: 1, Provider: "tdx", ProviderCode: "300866", ReportPeriod: period, ProviderFields: make([]domain.ProviderFloat32, 584)}
	r.ProviderFields[303] = domain.ProviderFloat32{Bits: math.Float32bits(123.5), Value: 123.5}
	conn, err := db.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	apply := func(run int64) {
		t.Helper()
		_, e := MaterializeFinancialSnapshotBatch(ctx, conn, run, fields, []IndexedFinancialRecord{{ID: 1, Revision: "revision", Record: r}})
		if e != nil {
			t.Fatal(e)
		}
	}
	apply(1)
	var value float64
	if err = conn.QueryRowContext(ctx, `SELECT research_and_development_expense FROM fundamental.statement_snapshot`).Scan(&value); err != nil || value != 123.5 {
		t.Fatal(value, err)
	}
	if _, err = conn.ExecContext(ctx, `UPDATE fundamental.provider_field SET valid_from='2025-01-01' WHERE canonical_field='research_and_development_expense'`); err != nil {
		t.Fatal(err)
	}
	apply(2)
	var count int
	if err = conn.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.statement_snapshot WHERE research_and_development_expense IS NOT NULL`).Scan(&count); err != nil || count != 0 {
		t.Fatal("narrowed mapping retained unsupported value", count, err)
	}
}

// Current valuation consumes amounts even without a filing/date; historical
// date queries still exclude unknown dates. No CNINFO identity is fabricated.
func TestFinancialAvailabilityWithoutFiling(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "db.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	id, err := UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sz300866"})
	if err != nil {
		t.Fatal(err)
	}
	fields, err := LoadSnapshotFields(ctx, db)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO meta.artifact(artifact_id,source,dataset,source_locator,fetched_at,sha256,content_length,local_path) VALUES(1,'tdx','professional_financial','fixture','2026-04-02','fixture',1,'fixture')`)
	if err != nil {
		t.Fatal(err)
	}
	conn, err := db.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	for i, year := range []int{2025, 2024, 2023} {
		period := time.Date(year, 12, 31, 0, 0, 0, 0, time.UTC)
		_, err = conn.ExecContext(ctx, `INSERT INTO fundamental.source_record VALUES(?,1,?,'300866',0,584,?,?)`, i+1, i+1, period, id)
		if err != nil {
			t.Fatal(err)
		}
		r := domain.ProviderFinancialRecord{InstrumentID: id, Provider: "tdx", ProviderCode: "300866", ReportPeriod: period, ProviderFields: make([]domain.ProviderFloat32, 584)}
		r.ProviderFields[229].Value = 123.5
		r.ProviderFields[206].Value = 33
		r.ProviderFields[313].Value = []float64{260401, 250230, 0}[i]
		records := []IndexedFinancialRecord{{ID: int64(i + 1), Revision: "fixture", Record: r}}
		if _, err = MaterializeFinancialSnapshotBatch(ctx, conn, 1, fields, records); err != nil {
			t.Fatal(err)
		}
		again, err := MaterializeFinancialSnapshotBatch(ctx, conn, 2, fields, records)
		if err != nil || again.Inserted+again.Updated+again.Removed != 0 {
			t.Fatal(again, err)
		}
	}
	conn.Close()
	var known, unknown, filings int
	if err = db.QueryRow(`SELECT count(*) FILTER(WHERE announcement_source='tdx' AND announcement_time='2026-04-01 16:00:00+00'),count(*) FILTER(WHERE announcement_source='unknown' AND announcement_time IS NULL),count(source_filing_id) FROM fundamental.statement_snapshot`).Scan(&known, &unknown, &filings); err != nil || known != 1 || unknown != 2 || filings != 0 {
		t.Fatal(known, unknown, filings, err)
	}

	// A different CNINFO date must not replace the valid primary TDX date.
	_, err = db.Exec(`INSERT INTO fundamental.filing(filing_id,instrument_id,source,source_filing_id,report_period,announcement_time,filing_type) VALUES(1,?,'cninfo','test','2025-12-31','2026-03-01','annual');`, id)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO fundamental.provider_filing_link(provider_source,provider_revision_key,provider_artifact_id,provider_code,report_period,instrument_id,filing_id,status,linker_version) VALUES('tdx','fixture',1,'300866','2025-12-31',?,1,'linked','test')`, id)
	if err != nil {
		t.Fatal(err)
	}
	r := domain.ProviderFinancialRecord{InstrumentID: id, Provider: "tdx", ProviderCode: "300866", ReportPeriod: time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC), ProviderFields: make([]domain.ProviderFloat32, 584)}
	r.ProviderFields[229].Value = 123.5
	r.ProviderFields[206].Value = 33
	r.ProviderFields[313].Value = 260401
	conn, err = db.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	_, err = MaterializeFinancialSnapshotBatch(ctx, conn, 3, fields, []IndexedFinancialRecord{{ID: 1, Revision: "fixture", Record: r}})
	conn.Close()
	if err != nil {
		t.Fatal(err)
	}
	var n int
	if err = db.QueryRow(`SELECT count(*) FROM fundamental.financial_observations_asof('300866',NULL,NULL,'2026-04-01 15:59:59+00') WHERE canonical_field='revenue'`).Scan(&n); err != nil || n != 0 {
		t.Fatal(n, err)
	}
	if err = db.QueryRow(`SELECT count(*) FROM fundamental.financial_observations_asof('300866',NULL,NULL,'2026-04-01 16:00:00+00') WHERE canonical_field='revenue'`).Scan(&n); err != nil || n != 1 {
		t.Fatal(n, err)
	}
	dir := filepath.Join(t.TempDir(), "rows")
	if _, err = db.Exec(`INSERT INTO fundamental.statement_rejection VALUES(1,'fixture_projection_reason',['revenue','total_assets'])`); err != nil {
		t.Fatal(err)
	}
	if err = ExportFinancialSQLiteRows(ctx, db, dir, []string{"300866"}, []string{"revenue"}, time.Date(2023, 1, 1, 0, 0, 0, 0, time.UTC), time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC), time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC), nil, nil); err != nil {
		t.Fatal(err)
	}
	states, err := os.ReadFile(filepath.Join(dir, "record_states.jsonl"))
	if err != nil || !bytes.Contains(states, []byte(`"fields":["revenue"]`)) || bytes.Contains(states, []byte("total_assets")) {
		t.Fatal("report reasons must retain only requested standard fields", string(states), err)
	}
	f, err := os.Open(filepath.Join(dir, "records.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	decoder := json.NewDecoder(f)
	for i := 0; i < 3; i++ {
		var row map[string]any
		if err = decoder.Decode(&row); err != nil {
			t.Fatal(err)
		}
		if row["revenue"] != "123.5000000000" {
			t.Fatal(row)
		}
	}
	end := time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC)
	prior := end.AddDate(-1, 0, 0)
	projection := map[string][]time.Time{"revenue": {prior, end}, "reported_ebit": {end}}
	projected := filepath.Join(t.TempDir(), "projected")
	if err = ExportFinancialSQLiteRows(ctx, db, projected, []string{"300866"}, []string{"revenue", "reported_ebit"}, prior, end, end.AddDate(0, 1, 0), projection, nil); err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(filepath.Join(projected, "records.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	rows := strings.Split(strings.TrimSpace(string(raw)), "\n")
	if len(rows) != 2 {
		t.Fatalf("unused old periods exported: %d", len(rows))
	}
	for i, raw := range rows {
		var row map[string]any
		if err = json.Unmarshal([]byte(raw), &row); err != nil {
			t.Fatal(err)
		}
		if row["revenue"] != "123.5000000000" || (i == 0 && row["reported_ebit"] != nil) || (i == 1 && row["reported_ebit"] != "33.0000000000") {
			t.Fatal(row)
		}
	}
	projection["reported_ebit"] = []time.Time{end.AddDate(0, 0, -1)}
	if ExportFinancialSQLiteRows(ctx, db, filepath.Join(t.TempDir(), "bad-period"), []string{"300866"}, []string{"revenue", "reported_ebit"}, prior, end, end.AddDate(0, 1, 0), projection, nil) == nil {
		t.Fatal("non-quarter period accepted")
	}

}

func TestCurrentFinancialExportDoesNotFillFromOlderRevision(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "db.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	id, err := UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sz300866"})
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO meta.artifact(artifact_id,source,dataset,source_locator,fetched_at,sha256,content_length,local_path) VALUES(1,'tdx','professional_financial','old','2026-04-01','old',1,'old'),(2,'tdx','professional_financial','new','2026-04-02','new',1,'new')`)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO fundamental.source_record VALUES(1,1,1,'300866',0,584,'2025-12-31',?), (2,2,1,'300866',0,584,'2025-12-31',?)`, id, id)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,report_period,ingest_run_id,announcement_source,revenue) VALUES(1,?,'2025-12-31',1,'unknown',123)`, id)
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(t.TempDir(), "rows")
	period := time.Date(2025, 12, 31, 0, 0, 0, 0, time.UTC)
	if err = ExportFinancialSQLiteRows(ctx, db, dir, []string{"300866"}, []string{"revenue"}, period, period, period.AddDate(0, 1, 0), nil, nil); err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(filepath.Join(dir, "records.jsonl"))
	var row map[string]any
	if err != nil || json.Unmarshal(raw, &row) != nil || row["revenue"] != nil || row["source_record_id"] != float64(2) {
		t.Fatal("unavailable latest value silently replaced by old revision", string(raw), err)
	}
}

func TestFrozenPublicationScopeSurvivesSourceAbsence(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "scope.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	check := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	id, err := UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHE", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sz300866"})
	check(err)
	other, err := UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600519"})
	check(err)
	_, err = db.Exec(`INSERT INTO meta.artifact(artifact_id,source,dataset,source_locator,fetched_at,sha256,content_length,local_path) VALUES(1,'tdx','professional_financial','test','2026-10-20','test',1,'test')`)
	check(err)
	_, err = db.Exec(`INSERT INTO fundamental.source_record VALUES(1,1,1,'300866',0,584,'2026-06-30',?)`, id)
	check(err)
	_, err = db.Exec(`INSERT INTO fundamental.statement_snapshot(source_record_id,instrument_id,report_period,ingest_run_id,announcement_source,revenue) VALUES(1,?,'2026-06-30',1,'unknown',123)`, id)
	check(err)
	_, err = db.Exec(`UPDATE core.instrument_identifier SET valid_from='2020-01-01',valid_to='2026-10-19' WHERE instrument_id=?`, id)
	check(err)
	_, err = db.Exec(`UPDATE core.instrument_identifier SET valid_from='2020-01-01' WHERE instrument_id=?`, other)
	check(err)
	scope := []FinancialExportSecurity{{InstrumentID: id, Ticker: "SZSE:300866", Name: "reviewed"}, {InstrumentID: other, Ticker: "SHSE:600519", Name: "no facts"}}
	period := time.Date(2026, 6, 30, 0, 0, 0, 0, time.UTC)
	cutoff := time.Date(2026, 10, 20, 16, 0, 0, 0, time.UTC)
	read := func(status string, wantRecords bool) {
		t.Helper()
		dir := filepath.Join(t.TempDir(), "rows")
		check(ExportFinancialSQLiteRows(ctx, db, dir, nil, []string{"revenue"}, period, period, cutoff, nil, scope))
		raw, err := os.ReadFile(filepath.Join(dir, "companies.jsonl"))
		check(err)
		lines := strings.Split(strings.TrimSpace(string(raw)), "\n")
		if len(lines) != 2 {
			t.Fatalf("scope shrank: %s", raw)
		}
		for _, line := range lines {
			var c map[string]any
			check(json.Unmarshal([]byte(line), &c))
			if c["instrument_id"] == float64(scope[0].InstrumentID) && c["source_identity_status"] != status {
				t.Fatalf("wrong source status: %s", line)
			}
		}
		raw, err = os.ReadFile(filepath.Join(dir, "records.jsonl"))
		check(err)
		if wantRecords {
			var row map[string]any
			check(json.Unmarshal(raw, &row))
			if row["revenue"] != "123.0000000000" || row["instrument_id"] != float64(id) {
				t.Fatalf("facts lost or mixed: %s", raw)
			}
		} else if len(bytes.TrimSpace(raw)) != 0 {
			t.Fatalf("unsafe identity exported facts: %s", raw)
		}
	}
	read("inactive_source_identifier", true)
	_, err = db.Exec(`INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,valid_from) VALUES(?,'tdx','symbol','sz300866','2026-10-20')`, other)
	check(err)
	read("blocked_security_identity", false)
	_, err = db.Exec(`DELETE FROM core.instrument_identifier WHERE instrument_id=? AND identifier_value='sz300866'`, other)
	check(err)
	_, err = db.Exec(`UPDATE core.instrument SET delist_date='2026-10-20' WHERE instrument_id=?`, id)
	check(err)
	read("blocked_security_identity", false)
	_, err = db.Exec(`UPDATE core.instrument SET delist_date=NULL WHERE instrument_id=?`, id)
	check(err)
	scope[0].InstrumentID = 999999
	read("blocked_security_identity", false)
	scope[0].InstrumentID = id
	scope = append(scope, scope[0])
	if ExportFinancialSQLiteRows(ctx, db, filepath.Join(t.TempDir(), "bad"), nil, []string{"revenue"}, period, period, cutoff, nil, scope) == nil {
		t.Fatal("duplicate scope accepted")
	}
}
