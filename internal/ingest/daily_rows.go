package ingest

import (
	"context"
	"database/sql"
	"time"

	"github.com/yinhm/alphalake/internal/domain"
	duckstore "github.com/yinhm/alphalake/internal/store/duckdb"
	"github.com/yinhm/alphalake/internal/validate"
)

type dailyApplyResult struct {
	Written     int
	Quarantined int
	RetryFrom   *time.Time
}

func applyDailyRows(ctx context.Context, db *sql.DB, runID int64, source string, instrumentID int64, bars []domain.DailyBar) (dailyApplyResult, error) {
	var result dailyApplyResult
	valid, quarantined, violations := validate.PartitionDailyBars(bars)
	result.Written = len(valid)
	result.Quarantined = len(quarantined)

	var earliest time.Time
	for _, bar := range quarantined {
		if bar.TradeDate.IsZero() {
			// A row without a date cannot provide a useful retry boundary. Its
			// validation evidence is still persisted atomically with the good rows.
			continue
		}
		if earliest.IsZero() || bar.TradeDate.Before(earliest) {
			earliest = bar.TradeDate
		}
	}
	if !earliest.IsZero() {
		day := time.Date(earliest.Year(), earliest.Month(), earliest.Day(), 0, 0, 0, 0, time.UTC)
		result.RetryFrom = &day
	}

	if err := duckstore.ApplyDailyIngestBatchForRun(
		ctx,
		db,
		runID,
		source,
		tdxDailyDataset,
		"daily_bar",
		duckstore.DailyRetryKey(instrumentID),
		valid,
		violations,
		result.RetryFrom,
	); err != nil {
		return dailyApplyResult{}, err
	}
	return result, nil
}
