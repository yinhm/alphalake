package ingest

import (
	"context"
	"fmt"
	"github.com/yinhm/alphalake/internal/calc"
	"github.com/yinhm/alphalake/internal/domain"
	store "github.com/yinhm/alphalake/internal/store/duckdb"
	"path/filepath"
	"testing"
	"time"
)

type windowSource struct {
	bad    bool
	calls  int
	cancel context.CancelFunc
}

func (f *windowSource) StockDailyBarsWindow(_ context.Context, id int64, _ string, start, end time.Time) ([]domain.DailyBar, error) {
	f.calls++
	if f.cancel != nil && f.calls == 2 {
		f.cancel()
		return nil, context.Canceled
	}
	day := end
	if f.bad {
		day = start.AddDate(0, 0, -1)
	}
	return []domain.DailyBar{{InstrumentID: id, TradeDate: day, Open: 10, High: 11, Low: 9, Close: 10, Volume: 100, Amount: 1000, Source: "tdx"}}, nil
}
func TestQuoteWindowDoesNotAdvanceDailyHistoryAndRejectsInvalidScope(t *testing.T) {
	ctx := t.Context()
	db, e := store.OpenInitialized(ctx, filepath.Join(t.TempDir(), "test.duckdb"))
	if e != nil {
		t.Fatal(e)
	}
	defer db.Close()
	id, e := store.UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY", Name: "test"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: "sh600004"})
	if e != nil {
		t.Fatal(e)
	}
	day := time.Date(2020, 6, 30, 0, 0, 0, 0, time.UTC)
	_, e = db.Exec(`INSERT INTO meta.checkpoint(source,dataset,checkpoint_key,checkpoint_value) VALUES('tdx','daily_ohlcv','sentinel','2019-01-01')`)
	if e != nil {
		t.Fatal(e)
	}
	f := &windowSource{}
	before := time.Now()
	r, e := SyncValuationQuoteWindow(ctx, db, f, []string{"sh600004"}, day)
	if e != nil || r.Written != 1 || !r.Complete {
		t.Fatal(r, e)
	}
	if b, e := store.DailyBoundaries(ctx, db, "tdx", []int64{id}); e != nil || len(b) != 1 || !b[id].From.IsZero() || b[id].Err != nil {
		t.Fatal("window falsely advanced full history", e)
	}
	var checkpoint string
	if e = db.QueryRow(`SELECT checkpoint_value FROM meta.checkpoint WHERE checkpoint_key='sentinel'`).Scan(&checkpoint); e != nil || checkpoint != "2019-01-01" {
		t.Fatal(checkpoint, e)
	}
	if _, e = store.ExportValuationQuote(ctx, db, "sh600004", day, before); e == nil {
		t.Fatal("new observation leaked into old cutoff")
	}
	if _, e = store.ExportValuationQuote(ctx, db, "sh600004", day, time.Now()); e != nil {
		t.Fatal(e)
	}
	f.bad = true
	r, e = SyncValuationQuoteWindow(ctx, db, f, []string{"sh600004", "sh999999"}, day)
	if e == nil || len(r.Failures) != 2 || r.Written != 0 || !r.Complete {
		t.Fatal(r, e)
	}
	var n int
	if e = db.QueryRow(`SELECT count(*) FROM meta.daily_receipt`).Scan(&n); e != nil || n != 1 {
		t.Fatal(n, e)
	}
	if _, e = SyncValuationQuoteWindow(ctx, db, f, []string{"bj920001"}, day); e == nil {
		t.Fatal("BSE accepted")
	}
	if _, e = SyncValuationQuoteWindow(ctx, db, f, []string{"sh600004", "sh600004"}, day); e == nil {
		t.Fatal("duplicate symbol accepted")
	}
}

func TestQuoteWindowSharesBarsWithoutPromotingHistory(t *testing.T) {
	ctx := t.Context()
	db, err := store.OpenInitialized(ctx, filepath.Join(t.TempDir(), "bars.duckdb"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	var id int64
	for _, symbol := range []string{"sh600005", "sh600004"} {
		id, err = store.UpsertInstrument(ctx, db, domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY"}, domain.Identifier{Provider: "tdx", Type: "symbol", Value: symbol})
		if err != nil {
			t.Fatal(err)
		}
	}
	day := time.Date(2020, 6, 30, 0, 0, 0, 0, time.UTC)
	symbols := []string{"sh600004", "sh999999"}
	f := &windowSource{}
	r, err := SyncValuationQuoteWindow(ctx, db, f, symbols, day)
	if err == nil || r.Written != 1 || len(r.Failures) != 1 {
		t.Fatal(r, err)
	}
	if _, err = store.ExportValuationQuote(ctx, db, symbols[0], day, time.Now()); err != nil {
		t.Fatal(err)
	}
	if got, err := store.AdjustmentSignatures(ctx, db, []int64{id}, tdxAdjustmentDataset, "tdx", calc.AdjustmentMethodAffineGBBQV1); err != nil || len(got) > 0 {
		t.Fatal("window became adjustment history", err)
	}
	run, err := store.StartIngestRun(ctx, db, "tdx", "daily_ohlcv", nil)
	if err != nil {
		t.Fatal(err)
	}
	bars, _ := f.StockDailyBarsWindow(ctx, id, symbols[0], day, day)
	bars[0].Close += 0.00000001
	if err = store.UpsertDailyBarsForRun(ctx, db, run, bars); err != nil {
		t.Fatal(err)
	}
	if err = store.FinishIngestRun(ctx, db, run, store.IngestRunCompleted, nil, nil); err != nil {
		t.Fatal(err)
	}
	for _, day := range []time.Time{day, day.AddDate(0, 0, 10)} {
		if _, err = SyncValuationQuoteWindow(ctx, db, f, symbols[:1], day); err != nil {
			t.Fatal(err)
		}
	}
	if b, e := store.DailyBoundaries(ctx, db, "tdx", []int64{id}); e != nil || !b[id].From.Equal(day) || b[id].Err != nil {
		t.Fatal(b, e)
	}
	if history, e := store.LoadDailyBars(ctx, db, id, "tdx"); e != nil || len(history) != 1 || !history[0].TradeDate.Equal(day) {
		t.Fatal(history, e)
	}
	cctx, cancel := context.WithCancel(ctx)
	defer cancel()
	r, err = SyncValuationQuoteWindow(cctx, db, &windowSource{cancel: cancel}, []string{"sh600004", "sh600005"}, day.AddDate(0, 0, 12))
	if err == nil || r.Written != 0 {
		t.Fatal(r, err)
	}
	var ok bool
	err = db.QueryRow(`SELECT count(*)=2 AND countif(history_synced)=1
		AND (SELECT count(*)=0 FROM market.ohlcv_archive)
		AND (SELECT count(*)=4 AND count(distinct version_id)=2 FROM meta.daily_receipt)
		AND (SELECT status='canceled' FROM meta.ingest_run WHERE ingest_run_id=?)
		FROM market.ohlcv_daily`, r.RunID).Scan(&ok)
	if err != nil || !ok {
		t.Fatal("duplicate bar, lost receipt or canceled write", err)
	}
}

type benchmarkQuoteSource struct{}

func (benchmarkQuoteSource) StockDailyBarsWindow(_ context.Context, id int64, _ string, _, end time.Time) ([]domain.DailyBar, error) {
	bars := make([]domain.DailyBar, 10)
	for i := range bars {
		bars[i] = domain.DailyBar{InstrumentID: id, TradeDate: end.AddDate(0, 0, -i), Open: 10, High: 11, Low: 9, Close: 10, Volume: 100, Amount: 1000, Source: "tdx"}
	}
	return bars, nil
}

// Fixed 256-symbol/2,560-observation workload isolates storage from network latency.
func BenchmarkSyncValuationQuoteWindow(b *testing.B) {
	ctx := context.Background()
	db, err := store.OpenInitialized(ctx, filepath.Join(b.TempDir(), "quotes.duckdb"))
	if err != nil {
		b.Fatal(err)
	}
	defer db.Close()
	observations := make([]domain.InstrumentObservation, 256)
	symbols := make([]string, len(observations))
	for i := range observations {
		symbols[i] = fmt.Sprintf("sh%06d", 600000+i)
		observations[i] = domain.InstrumentObservation{Instrument: domain.InstrumentRef{Type: domain.InstrumentEquity, ExchangeMIC: "XSHG", Currency: "CNY"}, Identifier: domain.Identifier{Provider: "tdx", Type: "symbol", Value: symbols[i]}}
	}
	if _, err = store.UpsertInstruments(ctx, db, observations); err != nil {
		b.Fatal(err)
	}
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		out, err := SyncValuationQuoteWindow(ctx, db, benchmarkQuoteSource{}, symbols, time.Date(2020, 6, 30, 0, 0, 0, 0, time.UTC))
		if err != nil || out.Written != 2560 || !out.Complete {
			b.Fatal(out, err)
		}
	}
}
