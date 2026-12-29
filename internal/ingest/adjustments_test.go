package ingest

import (
	"context"
	"errors"
	"fmt"
	"path/filepath"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/calc"
	"github.com/yinhm/alphalake/internal/domain"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

func TestCalculateTDXAdjustmentsBuildsSegmentsAndSkipsCleanInputs(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "calc.duckdb"))
	if err != nil {
		t.Fatalf("OpenInitialized() error = %v", err)
	}
	defer db.Close()
	seedRunID, err := duckstore.StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}

	instrumentID, err := duckstore.UpsertInstrument(ctx, db,
		domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY", Name: "Test"},
		domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600001"},
	)
	if err != nil {
		t.Fatalf("UpsertInstrument() error = %v", err)
	}
	day1 := time.Date(2026, 6, 1, 0, 0, 0, 0, time.UTC)
	day2 := time.Date(2026, 6, 2, 0, 0, 0, 0, time.UTC)
	bars := []domain.DailyBar{
		{InstrumentID: instrumentID, TradeDate: day1, Open: 10, High: 11, Low: 9, Close: 10, Volume: 1000, Amount: 10000, Source: "tdx"},
		{InstrumentID: instrumentID, TradeDate: day2, Open: 9, High: 10, Low: 8, Close: 9, Volume: 1000, Amount: 9000, Source: "tdx"},
	}
	if err := duckstore.UpsertDailyBarsForRun(ctx, db, seedRunID, bars); err != nil {
		t.Fatalf("UpsertDailyBarsForRun() error = %v", err)
	}
	actionRun, err := duckstore.StartIngestRun(ctx, db, "tdx", "corporate_action", nil)
	if err != nil {
		t.Fatalf("StartIngestRun() error = %v", err)
	}
	action := domain.CorporateAction{
		InstrumentID: instrumentID, ActionDate: day2, ActionType: "distribution", Source: "tdx", SourceCategory: 1,
		SourceRecordID: "sh600001:20260602:1", CashDividendPer10: 10, RawC1: 10,
	}
	if err := duckstore.ReplaceCorporateActionSnapshotForRun(ctx, db, actionRun, instrumentID, "tdx", []domain.CorporateAction{action}, nil); err != nil {
		t.Fatalf("ReplaceCorporateActionSnapshotForRun() error = %v", err)
	}

	first, err := CalculateTDXAdjustmentsWithOptions(ctx, db, AdjustmentOptions{Scope: MarketScope{AllMarket: true}})
	if err != nil {
		t.Fatalf("first CalculateTDXAdjustments() error = %v", err)
	}
	if first.RunID <= 0 || first.Calculated != 1 || first.Segments != 2 {
		t.Fatalf("first summary = %#v", first)
	}

	var count int
	var oldAdd, newHFQAdd float64
	if err := db.QueryRowContext(ctx, `
		SELECT count(*), min(qfq_add), max(hfq_add)
		FROM market.adjustment_segment
		WHERE instrument_id=? AND method=? AND source='tdx' AND ingest_run_id=?
	`, instrumentID, calc.AdjustmentMethodAffineGBBQV1, first.RunID).Scan(&count, &oldAdd, &newHFQAdd); err != nil {
		t.Fatalf("query segments: %v", err)
	}
	if count != 2 || oldAdd != -1 || newHFQAdd != 1 {
		t.Fatalf("segments count/qfqAdd/hfqAdd = %d/%.3f/%.3f", count, oldAdd, newHFQAdd)
	}

	second, err := CalculateTDXAdjustmentsWithOptions(ctx, db, AdjustmentOptions{Scope: MarketScope{AllMarket: true}})
	if err != nil {
		t.Fatalf("second CalculateTDXAdjustments() error = %v", err)
	}
	if second.Calculated != 0 || second.Skipped == 0 {
		t.Fatalf("clean-input summary = %#v, want skipped without calculation", second)
	}
	var outputRun int64
	if err := db.QueryRowContext(ctx, `
		SELECT output_ingest_run_id FROM meta.derived_state
		WHERE dataset=? AND instrument_id=? AND source='tdx' AND method=?
	`, tdxAdjustmentDataset, instrumentID, calc.AdjustmentMethodAffineGBBQV1).Scan(&outputRun); err != nil {
		t.Fatalf("query derived state: %v", err)
	}
	if outputRun != first.RunID {
		t.Fatalf("clean rerun changed derived output run to %d, want %d", outputRun, first.RunID)
	}

	// Correct a historical input without adding a newer market date. Upsert updates
	// ingested_at, which must change the input signature and dirty the instrument.
	bars[0].Close = 10.5
	bars[0].High = 11.5
	if err := duckstore.UpsertDailyBarsForRun(ctx, db, seedRunID, []domain.DailyBar{bars[0]}); err != nil {
		t.Fatalf("historical UpsertDailyBarsForRun() error = %v", err)
	}
	third, err := CalculateTDXAdjustmentsWithOptions(ctx, db, AdjustmentOptions{Scope: MarketScope{AllMarket: true}})
	if err != nil {
		t.Fatalf("third CalculateTDXAdjustments() error = %v", err)
	}
	if third.Calculated != 1 {
		t.Fatalf("dirty-input summary = %#v, want recalculation", third)
	}
	if err := db.QueryRowContext(ctx, `
		SELECT output_ingest_run_id FROM meta.derived_state
		WHERE dataset=? AND instrument_id=? AND source='tdx' AND method=?
	`, tdxAdjustmentDataset, instrumentID, calc.AdjustmentMethodAffineGBBQV1).Scan(&outputRun); err != nil {
		t.Fatalf("query refreshed derived state: %v", err)
	}
	if outputRun != third.RunID {
		t.Fatalf("derived output run = %d, want %d", outputRun, third.RunID)
	}
}

func TestCalculateTDXAdjustmentsContinuesAfterInvalidInstrument(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "partial.duckdb"))
	if err != nil {
		t.Fatalf("OpenInitialized() error = %v", err)
	}
	defer db.Close()
	seedRunID, err := duckstore.StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}

	goodID, err := duckstore.UpsertInstrument(ctx, db,
		domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY", Name: "Good"},
		domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600001"},
	)
	if err != nil {
		t.Fatalf("UpsertInstrument(good) error = %v", err)
	}
	badID, err := duckstore.UpsertInstrument(ctx, db,
		domain.InstrumentRef{Type: domain.InstrumentETF, ExchangeMIC: "XSHG", Currency: "CNY", Name: "Bad"},
		domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh510001"},
	)
	if err != nil {
		t.Fatalf("UpsertInstrument(bad) error = %v", err)
	}
	day1 := time.Date(2026, 6, 1, 0, 0, 0, 0, time.UTC)
	day2 := time.Date(2026, 6, 2, 0, 0, 0, 0, time.UTC)
	for _, id := range []int64{goodID, badID} {
		if err := duckstore.UpsertDailyBarsForRun(ctx, db, seedRunID, []domain.DailyBar{
			{InstrumentID: id, TradeDate: day1, Open: 10, High: 11, Low: 9, Close: 10, Volume: 1000, Amount: 10000, Source: "tdx"},
			{InstrumentID: id, TradeDate: day2, Open: 10, High: 11, Low: 9, Close: 10, Volume: 1000, Amount: 10000, Source: "tdx"},
		}); err != nil {
			t.Fatalf("UpsertDailyBarsForRun(%d) error = %v", id, err)
		}
	}
	actionRun, err := duckstore.StartIngestRun(ctx, db, "tdx", "corporate_action", nil)
	if err != nil {
		t.Fatalf("StartIngestRun() error = %v", err)
	}
	badScale := domain.CorporateAction{
		InstrumentID: badID, ActionDate: day2, ActionType: "scale", Source: "tdx", SourceCategory: 11,
		SourceRecordID: "sh510001:20260602:11", ScaleFactor: -2, RawC3: -2,
	}
	if err := duckstore.ReplaceCorporateActionSnapshotForRun(ctx, db, actionRun, badID, "tdx", []domain.CorporateAction{badScale}, nil); err != nil {
		t.Fatalf("seed bad action: %v", err)
	}

	summary, err := CalculateTDXAdjustmentsWithOptions(ctx, db, AdjustmentOptions{Scope: MarketScope{AllMarket: true}})
	var batchErr *AdjustmentBatchError
	if !errors.As(err, &batchErr) {
		t.Fatalf("error = %v, want AdjustmentBatchError", err)
	}
	if summary.Calculated != 1 || len(summary.Failures) != 1 || summary.Failures[0].Symbol != "sh510001" {
		t.Fatalf("summary = %#v", summary)
	}
	var status string
	if err := db.QueryRowContext(ctx, `SELECT status FROM meta.ingest_run WHERE ingest_run_id=?`, summary.RunID).Scan(&status); err != nil {
		t.Fatalf("query run: %v", err)
	}
	if status != duckstore.IngestRunPartial {
		t.Fatalf("status = %q, want partial", status)
	}
}

func TestAdjustmentBatchesKeepOrderAndIsolateCorrections(t *testing.T) {
	ctx := t.Context()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "batches.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	// Cross a batch boundary. The final symbol has a valuation quote only.
	_, err = db.Exec(`INSERT INTO core.instrument(instrument_id,instrument_type,exchange_mic) SELECT i,'equity','XSHG' FROM range(1,35) t(i);
 INSERT INTO core.instrument_identifier(instrument_id,provider,identifier_type,identifier_value,is_primary)
 SELECT i,'tdx','symbol','sh'||(600000+i),true FROM range(1,35) t(i);
 INSERT INTO market.ohlcv_daily(instrument_id,trade_date,source,open,high,low,close,volume,amount,up_count,down_count,version_id,history_synced,ingest_run_id)
 SELECT i,d,'tdx',i,i+1,i,i,1000,1000*i,0,0,i,i!=34,1 FROM range(1,35) t(i) CROSS JOIN (VALUES(DATE '2026-01-06'),(DATE '2026-01-05')) days(d);
 INSERT INTO market.corporate_action(instrument_id,action_date,source,action_type,source_category,source_record_id)
 VALUES(1,'2026-01-06','tdx','distribution',1,'b'),(1,'2026-01-06','tdx','distribution',1,'a')`)
	if err != nil {
		t.Fatal(err)
	}
	run := func(want int) {
		t.Helper()
		n := 0
		result, err := CalculateTDXAdjustmentsWithOptions(ctx, db, AdjustmentOptions{Scope: MarketScope{AllMarket: true}, OnProgress: func(p AdjustmentProgress) {
			n++
			if p.Total != 34 || p.Processed != n || p.Symbol != fmt.Sprintf("sh%06d", 600000+n) {
				t.Fatal(p)
			}
		}})
		if err != nil || n != 34 || result.Calculated != want || result.Skipped != 34-want {
			t.Fatal(result, err)
		}
	}
	run(33)
	run(0)
	var ok bool
	err = db.QueryRow(`SELECT count(*)=33 AND countif(ends_with(input_signature,':actions:0:-'))=32
 AND countif(instrument_id=1 AND starts_with(input_signature,'content-v1:daily:2:') AND ends_with(input_signature,':actions:2:'||md5('a;b')))=1
 FROM meta.derived_state`).Scan(&ok)
	if err != nil || !ok {
		t.Fatal("batched signature changed action order, multiplicity or membership", err)
	}
	if _, err = db.Exec("UPDATE market.ohlcv_daily SET close=34 WHERE instrument_id=33 AND trade_date='2026-01-05'"); err != nil {
		t.Fatal(err)
	}
	run(1)
	run(0)
}
