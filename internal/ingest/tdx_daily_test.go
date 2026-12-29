package ingest

import (
	"context"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

type fakeTDXDailySource struct {
	observations []domain.InstrumentObservation
	bars         []domain.DailyBar
	since        []domain.DailyBar
	sinceCalls   []time.Time
}

func (f *fakeTDXDailySource) InstrumentSnapshot(context.Context) (domain.InstrumentMasterSnapshot, error) {
	return testMasterSnapshot(time.Date(2026, 9, 3, 0, 0, 0, 0, time.UTC), true, f.observations), nil
}

func (f *fakeTDXDailySource) StockDailyBars(_ context.Context, instrumentID int64, _ string) ([]domain.DailyBar, error) {
	return barsWithInstrumentID(f.bars, instrumentID), nil
}

func (f *fakeTDXDailySource) StockDailyBarsSince(_ context.Context, instrumentID int64, _ string, since time.Time) ([]domain.DailyBar, error) {
	f.sinceCalls = append(f.sinceCalls, since)
	return barsWithInstrumentID(f.since, instrumentID), nil
}

func (f *fakeTDXDailySource) StockDailyBarsWindow(ctx context.Context, id int64, symbol string, start, end time.Time) ([]domain.DailyBar, error) {
	if f.since == nil {
		return f.StockDailyBars(ctx, id, symbol)
	}
	return f.StockDailyBarsSince(ctx, id, symbol, start)
}

func TestSyncTDXDailyPersistsLineageAndThenUsesIncrementalBoundary(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "alphalake.duckdb"))
	if err != nil {
		t.Fatalf("OpenInitialized() error = %v", err)
	}
	defer db.Close()

	day1 := time.Date(2026, 9, 3, 0, 0, 0, 0, time.UTC)
	day2 := time.Date(2026, 9, 4, 0, 0, 0, 0, time.UTC)
	source := &fakeTDXDailySource{
		observations: []domain.InstrumentObservation{{
			Instrument: domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY", Name: "贵州茅台"},
			Identifier: domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600519"},
		}},
		bars: []domain.DailyBar{{
			TradeDate: day1, Open: 1500, High: 1520, Low: 1490, Close: 1510,
			Volume: 1234567, Amount: 1.86e9, Source: "tdx",
		}},
	}

	if _, err = duckstore.UpsertInstruments(ctx, db, source.observations); err != nil {
		t.Fatal(err)
	}
	opts := TDXDailySyncOptions{Scope: MarketScope{Symbols: []string{"sh600519"}}}
	first, err := SyncAllTDXDailyWithOptions(ctx, db, source, opts)
	if err != nil {
		t.Fatalf("first single daily sync error = %v", err)
	}
	if first.RunID <= 0 || first.Bars != 1 || first.Quarantined != 0 {
		t.Fatalf("first summary = %#v", first)
	}

	var instrumentID, rowRunID int64
	if err := db.QueryRowContext(ctx, `
		SELECT i.instrument_id, d.ingest_run_id
		FROM core.instrument_identifier i
		JOIN market.ohlcv_daily d USING (instrument_id)
		WHERE i.provider='tdx' AND i.identifier_value='sh600519' AND d.trade_date=?
	`, day1).Scan(&instrumentID, &rowRunID); err != nil {
		t.Fatalf("query first row lineage: %v", err)
	}
	if rowRunID != first.RunID {
		t.Fatalf("row ingest_run_id=%d, want %d", rowRunID, first.RunID)
	}

	source.since = []domain.DailyBar{
		{TradeDate: day1, Open: 1501, High: 1521, Low: 1491, Close: 1511, Volume: 123, Amount: 1, Source: "tdx"},
		{TradeDate: day2, Open: 1510, High: 1530, Low: 1500, Close: 1520, Volume: 456, Amount: 2, Source: "tdx"},
	}
	second, err := SyncAllTDXDailyWithOptions(ctx, db, source, opts)
	if err != nil {
		t.Fatalf("second single daily sync error = %v", err)
	}
	if second.Bars != 2 || len(source.sinceCalls) != 1 || !source.sinceCalls[0].Equal(day1) {
		t.Fatalf("second summary/calls = %#v / %#v", second, source.sinceCalls)
	}

	var count int
	if err := db.QueryRowContext(ctx, `SELECT count(*) FROM market.ohlcv_daily WHERE instrument_id=?`, instrumentID).Scan(&count); err != nil {
		t.Fatal(err)
	}
	if count != 2 {
		t.Fatalf("bar count=%d, want 2", count)
	}
}

func TestSyncTDXDailyRejectsUnsupportedInstrumentType(t *testing.T) {
	ctx := context.Background()
	db, err := duckstore.OpenInitialized(ctx, filepath.Join(t.TempDir(), "unsupported.duckdb"))
	if err != nil {
		t.Fatalf("OpenInitialized() error = %v", err)
	}
	defer db.Close()

	source := &fakeTDXDailySource{observations: []domain.InstrumentObservation{{
		Instrument: domain.InstrumentRef{Type: domain.InstrumentIndex, ExchangeMIC: "XSHG", Currency: "CNY", Name: "上证指数"},
		Identifier: domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh000001"},
	}}}

	if _, err = duckstore.UpsertInstruments(ctx, db, source.observations); err != nil {
		t.Fatal(err)
	}
	_, err = SyncAllTDXDailyWithOptions(ctx, db, source, TDXDailySyncOptions{Scope: MarketScope{Symbols: []string{"sh000001"}}})
	if err == nil || !strings.Contains(err.Error(), "not supported") {
		t.Fatalf("single daily sync error = %v, want unsupported type error", err)
	}

	var count int
	if err := db.QueryRowContext(ctx, `SELECT count(*) FROM market.ohlcv_daily`).Scan(&count); err != nil {
		t.Fatalf("count bars: %v", err)
	}
	if count != 0 {
		t.Fatalf("bar count = %d, want 0", count)
	}
}

// testMasterSnapshot supplies explicit exchange partitions for test observations.
func testMasterSnapshot(day time.Time, complete bool, observations []domain.InstrumentObservation) domain.InstrumentMasterSnapshot {
	snapshot := domain.InstrumentMasterSnapshot{Source: "tdx", AsOfDate: day, Observations: observations}
	indexes := map[string]int{}
	for _, observation := range observations {
		mic := observation.Instrument.ExchangeMIC
		index, ok := indexes[mic]
		if !ok {
			index = len(snapshot.Partitions)
			indexes[mic] = index
			snapshot.Partitions = append(snapshot.Partitions, domain.InstrumentMasterPartition{Key: mic, ExchangeMIC: mic, Complete: complete})
		}
		snapshot.Partitions[index].Observations = append(snapshot.Partitions[index].Observations, observation)
	}
	return snapshot
}
