package ingest

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

const tdxDailyDataset = "daily_ohlcv"

// TDXIncrementalDailySource extends the initial source boundary with an
// inclusive incremental fetch used by all-market synchronization.
type TDXIncrementalDailySource interface {
	instrumentSnapshotSource
	QuoteWindowSource
	StockDailyBars(context.Context, int64, string) ([]domain.DailyBar, error)
	StockDailyBarsSince(context.Context, int64, string, time.Time) ([]domain.DailyBar, error)
}

type TDXDailySyncSummary struct {
	RunID          int64
	Instruments    int
	Attempted      int
	Synced         int
	Skipped        int
	Bars           int
	Quarantined    int
	Failures       []MarketFailure
	MasterFailures []InstrumentMasterFailure
}

type TDXDailyProgress struct {
	RunID       int64
	Processed   int
	Total       int
	Synced      int
	Failed      int
	Quarantined int
	Symbol      string
}

type TDXDailySyncOptions struct {
	Scope      MarketScope
	OnProgress func(TDXDailyProgress)
}

type TDXDailyBatchError struct {
	Failures []MarketFailure
}

func (e *TDXDailyBatchError) Error() string {
	if e == nil || len(e.Failures) == 0 {
		return ""
	}
	first := e.Failures[0]
	return fmt.Sprintf("%d TDX instruments failed; first %s: %v", len(e.Failures), first.Symbol, first.Err)
}

// SyncAllTDXDailyWithOptions uses the selected TDX instruments and
// synchronizes canonical daily history for equities and ETFs. Structural bad
// rows are quarantined individually: valid rows still advance, while the
// earliest quarantined calendar day is retained as a durable retry checkpoint.
func SyncAllTDXDailyWithOptions(ctx context.Context, db *sql.DB, source TDXIncrementalDailySource, options TDXDailySyncOptions) (summary TDXDailySyncSummary, retErr error) {
	if db == nil {
		return summary, fmt.Errorf("duckdb is nil")
	}
	if source == nil {
		return summary, fmt.Errorf("TDX source is nil")
	}

	runID, err := duckstore.StartIngestRun(ctx, db, "tdx", tdxDailyDataset, nil)
	if err != nil {
		return summary, fmt.Errorf("start TDX daily ingest run: %w", err)
	}
	summary.RunID = runID
	defer func() {
		finalizeTrackedRun(ctx, db, runID, ingestRunStatus(summary, retErr), &retErr)
	}()

	master, err := options.Scope.instruments(ctx, db, runID, source)
	if err != nil {
		return summary, fmt.Errorf("resolve TDX scope: %w", err)
	}
	observations := master.Observations

	summary.MasterFailures = master.Failures
	summary.Failures = master.unresolved
	summary.Instruments = len(master.unresolved) + len(observations)
	ids := make([]int64, 0, len(observations))
	for _, o := range observations {
		if equityOrETF(o.Instrument.Type) {
			ids = append(ids, o.Instrument.InstrumentID)
		}
	}
	boundaries, err := duckstore.DailyBoundaries(ctx, db, "tdx", ids)
	if err != nil {
		return summary, err
	}
	eligibleTotal := len(ids)
	end := domain.CompletedMarketDate(time.Now())
	for _, observation := range observations {
		if err := ctx.Err(); err != nil {
			return summary, err
		}
		if !equityOrETF(observation.Instrument.Type) {
			summary.Skipped++
			continue
		}
		summary.Attempted++
		symbol := observation.Identifier.Value
		instrumentID := observation.Instrument.InstrumentID
		b := boundaries[instrumentID]
		if b.Err != nil {
			summary.Failures = append(summary.Failures, MarketFailure{Symbol: symbol, Err: b.Err})
			reportTDXDailyProgress(options, summary, eligibleTotal, symbol)
			continue
		}

		var bars []domain.DailyBar
		if !options.Scope.AllMarket {
			start := end.AddDate(-10, 0, 0)
			if !b.From.IsZero() {
				start = b.From
			}
			bars, err = source.StockDailyBarsWindow(ctx, instrumentID, symbol, start, end)
			if err == nil && len(bars) == 0 {
				err = fmt.Errorf("empty historical window %s", symbol)
			}
		} else if !b.From.IsZero() {
			bars, err = source.StockDailyBarsSince(ctx, instrumentID, symbol, b.From)
		} else {
			bars, err = source.StockDailyBars(ctx, instrumentID, symbol)
		}
		if err != nil {
			summary.Failures = append(summary.Failures, MarketFailure{Symbol: symbol, Err: err})
			reportTDXDailyProgress(options, summary, eligibleTotal, symbol)
			continue
		}

		applied, err := applyDailyRows(ctx, db, runID, observation.Identifier.Provider, instrumentID, bars)
		if err != nil {
			summary.Failures = append(summary.Failures, MarketFailure{Symbol: symbol, Err: err})
			reportTDXDailyProgress(options, summary, eligibleTotal, symbol)
			continue
		}
		summary.Synced++
		summary.Bars += applied.Written
		summary.Quarantined += applied.Quarantined
		reportTDXDailyProgress(options, summary, eligibleTotal, symbol)
	}

	if len(summary.Failures) != 0 {
		return summary, &TDXDailyBatchError{Failures: summary.Failures}
	}
	return summary, nil
}

func reportTDXDailyProgress(options TDXDailySyncOptions, summary TDXDailySyncSummary, total int, symbol string) {
	if options.OnProgress == nil {
		return
	}
	options.OnProgress(TDXDailyProgress{
		RunID: summary.RunID, Processed: summary.Attempted, Total: total,
		Synced: summary.Synced, Failed: len(summary.Failures) + len(summary.MasterFailures), Quarantined: summary.Quarantined, Symbol: symbol,
	})
}

func ingestRunStatus(summary TDXDailySyncSummary, runErr error) string {
	if errors.Is(runErr, context.Canceled) || errors.Is(runErr, context.DeadlineExceeded) {
		return duckstore.IngestRunCanceled
	}
	if runErr == nil && summary.Quarantined == 0 && len(summary.MasterFailures) == 0 {
		return duckstore.IngestRunCompleted
	}
	if runErr == nil {
		return duckstore.IngestRunPartial
	}
	if (len(summary.Failures) > 0 || len(summary.MasterFailures) > 0 || summary.Quarantined > 0) && summary.Synced > 0 {
		return duckstore.IngestRunPartial
	}
	return duckstore.IngestRunFailed
}
