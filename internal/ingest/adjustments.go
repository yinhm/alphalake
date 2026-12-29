package ingest

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"slices"

	"github.com/yinhm/alphalake/internal/calc"

	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
)

const tdxAdjustmentDataset = "adjustment_segment"

type AdjustmentSummary struct {
	RunID       int64
	Instruments int
	Attempted   int
	Calculated  int
	Skipped     int
	Segments    int
	Failures    []MarketFailure
}

type AdjustmentProgress struct {
	RunID      int64
	Processed  int
	Total      int
	Calculated int
	Failed     int
	Symbol     string
}

type AdjustmentOptions struct {
	Scope      MarketScope
	OnProgress func(AdjustmentProgress)
}

type AdjustmentBatchError struct {
	Failures []MarketFailure
}

func (e *AdjustmentBatchError) Error() string {
	if e == nil || len(e.Failures) == 0 {
		return ""
	}
	first := e.Failures[0]
	return fmt.Sprintf("%d adjustment instruments failed; first %s: %v", len(e.Failures), first.Symbol, first.Err)
}

// CalculateTDXAdjustmentsWithOptions rebuilds adjustment segments strictly from
// canonical TDX daily bars and corporate actions already stored in DuckDB. It
// performs no network access. Only changed instruments load bars into Go for calculation.
func CalculateTDXAdjustmentsWithOptions(ctx context.Context, db *sql.DB, options AdjustmentOptions) (summary AdjustmentSummary, retErr error) {
	if db == nil {
		return summary, fmt.Errorf("duckdb is nil")
	}

	runID, err := duckstore.StartIngestRun(ctx, db, "tdx", tdxAdjustmentDataset, nil)
	if err != nil {
		return summary, fmt.Errorf("start adjustment calculation run: %w", err)
	}
	summary.RunID = runID
	defer func() {
		finalizeTrackedRun(ctx, db, runID, adjustmentRunStatus(summary, retErr), &retErr)
	}()

	master, err := options.Scope.instruments(ctx, db, runID, nil)
	instruments := master.Observations
	if err != nil {
		return summary, fmt.Errorf("list TDX instruments: %w", err)
	}
	summary.Failures = master.unresolved
	summary.Instruments = len(master.unresolved) + len(instruments)
	eligibleTotal := countMarketEligible(instruments)

	// Bound ordered string aggregates even for a full-market replay.
	for batch := range slices.Chunk(instruments, 32) {
		if err := ctx.Err(); err != nil {
			return summary, err
		}
		ids := make([]int64, 0, len(batch))
		for _, instrument := range batch {
			if equityOrETF(instrument.Instrument.Type) {
				ids = append(ids, instrument.Instrument.InstrumentID)
			}
		}
		signatures, batchErr := duckstore.AdjustmentSignatures(ctx, db, ids, tdxAdjustmentDataset, "tdx", calc.AdjustmentMethodAffineGBBQV1)
		for _, instrument := range batch {
			if err := ctx.Err(); err != nil {
				return summary, err
			}
			if !equityOrETF(instrument.Instrument.Type) {
				summary.Skipped++
				continue
			}
			summary.Attempted++
			id, symbol := instrument.Instrument.InstrumentID, instrument.Identifier.Value
			sig, hasDaily := signatures[id]
			switch {
			case batchErr != nil:
				summary.Failures = append(summary.Failures, MarketFailure{Symbol: symbol, Err: batchErr})
			case !hasDaily || sig.Input == sig.Previous:
				summary.Skipped++
			default:
				n, err := calculateTDXAdjustment(ctx, db, runID, id, sig.Input)
				if err != nil {
					summary.Failures = append(summary.Failures, MarketFailure{Symbol: symbol, Err: err})
				} else {
					summary.Calculated++
					summary.Segments += n
				}
			}
			reportAdjustmentProgress(options, summary, eligibleTotal, symbol)
		}
	}
	if len(summary.Failures) != 0 {
		return summary, &AdjustmentBatchError{Failures: summary.Failures}
	}
	return summary, nil
}

func calculateTDXAdjustment(ctx context.Context, db *sql.DB, runID, instrumentID int64, inputSignature string) (int, error) {
	bars, err := duckstore.LoadDailyBars(ctx, db, instrumentID, "tdx")
	if err != nil {
		return 0, err
	}
	actions, err := duckstore.LoadCorporateActions(ctx, db, instrumentID, "tdx")
	if err != nil {
		return 0, err
	}
	segments, err := calc.AdjustmentSegments(bars, actions, calc.AdjustmentMethodAffineGBBQV1, "tdx")
	if err != nil {
		return 0, err
	}
	if err := duckstore.ReplaceAdjustmentSegmentsAndStateForRun(
		ctx, db, runID, instrumentID, tdxAdjustmentDataset,
		calc.AdjustmentMethodAffineGBBQV1, "tdx", inputSignature, segments,
	); err != nil {
		return 0, err
	}
	return len(segments), nil
}

func reportAdjustmentProgress(options AdjustmentOptions, summary AdjustmentSummary, total int, symbol string) {
	if options.OnProgress == nil {
		return
	}
	options.OnProgress(AdjustmentProgress{
		RunID:      summary.RunID,
		Processed:  summary.Attempted,
		Total:      total,
		Calculated: summary.Calculated,
		Failed:     len(summary.Failures),
		Symbol:     symbol,
	})
}

func adjustmentRunStatus(summary AdjustmentSummary, runErr error) string {
	if errors.Is(runErr, context.Canceled) || errors.Is(runErr, context.DeadlineExceeded) {
		return duckstore.IngestRunCanceled
	}
	if runErr == nil {
		return duckstore.IngestRunCompleted
	}
	if len(summary.Failures) > 0 && summary.Calculated > 0 {
		return duckstore.IngestRunPartial
	}
	return duckstore.IngestRunFailed
}
