package duckdb

import (
	"context"
	"path/filepath"
	"testing"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
)

func TestDailyBoundariesSeparateHistoryAndRetry(t *testing.T) {
	ctx := context.Background()
	db, err := OpenInitialized(ctx, filepath.Join(t.TempDir(), "checkpoint.duckdb"))
	if err != nil {
		t.Fatalf("OpenInitialized() error = %v", err)
	}
	defer db.Close()
	seedRunID, err := StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}

	instrumentID, err := UpsertInstrument(ctx, db,
		domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY", Name: "贵州茅台"},
		domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600519"},
	)
	if err != nil {
		t.Fatalf("UpsertInstrument() error = %v", err)
	}

	first := time.Date(2026, 9, 2, 0, 0, 0, 0, time.UTC)
	last := time.Date(2026, 9, 3, 0, 0, 0, 0, time.UTC)
	bars := []domain.DailyBar{
		{InstrumentID: instrumentID, TradeDate: last, Open: 10, High: 11, Low: 9, Close: 10, Source: "tdx"},
		{InstrumentID: instrumentID, TradeDate: first, Open: 9, High: 10, Low: 8, Close: 9, Source: "tdx"},
	}
	if err := UpsertDailyBarsForRun(ctx, db, seedRunID, bars); err != nil {
		t.Fatalf("UpsertDailyBarsForRun() error = %v", err)
	}

	retryOnly, bad, empty := instrumentID+1, instrumentID+2, instrumentID+3
	for id, text := range map[int64]string{instrumentID: "2026-09-04", retryOnly: "2026-08-31", bad: "no-date"} {
		if err = SetCheckpoint(ctx, db, "tdx", "daily_ohlcv", DailyRetryKey(id), text); err != nil {
			t.Fatal(err)
		}
	}
	got, err := DailyBoundaries(ctx, db, "tdx", []int64{instrumentID, retryOnly, bad, empty})
	if err != nil || len(got) != 4 || !got[instrumentID].From.Equal(last) || got[retryOnly].From.Format(time.DateOnly) != "2026-08-31" || got[bad].Err == nil || !got[empty].From.IsZero() {
		t.Fatal(got, err)
	}
	other, err := DailyBoundaries(ctx, db, "futu", []int64{instrumentID})
	if err != nil || len(other) != 1 || !other[instrumentID].From.IsZero() {
		t.Fatal(other, err)
	}
}
