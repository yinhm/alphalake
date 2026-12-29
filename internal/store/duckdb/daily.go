package duckdb

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"errors"
	"fmt"
	"strings"
	"time"

	duckdbgo "github.com/duckdb/duckdb-go/v2"
	"github.com/yinhm/alphalake/internal/domain"
)

const dailyStageTable = "_alphalake_daily_stage"

// LatestHistoryDate excludes bars acquired only by bounded quote windows.
func LatestHistoryDate(ctx context.Context, db *sql.DB, instrumentID int64, source string) (time.Time, bool, error) {
	if db == nil {
		return time.Time{}, false, errors.New("duckdb is nil")
	}
	if instrumentID <= 0 {
		return time.Time{}, false, errors.New("instrument ID must be positive")
	}
	if strings.TrimSpace(source) == "" {
		return time.Time{}, false, errors.New("source is required")
	}

	var latest sql.NullTime
	if err := db.QueryRowContext(ctx, `
		SELECT max(trade_date)
		FROM market.ohlcv_daily
		WHERE history_synced AND instrument_id = ? AND source = ?
	`, instrumentID, source).Scan(&latest); err != nil {
		return time.Time{}, false, fmt.Errorf("query latest daily date: %w", err)
	}
	if !latest.Valid {
		return time.Time{}, false, nil
	}
	return latest.Time, true, nil
}

// UpsertDailyBarsForRun writes canonical bars and records which ingest run most
// recently inserted/refreshed each observation.
func UpsertDailyBarsForRun(ctx context.Context, db *sql.DB, ingestRunID int64, bars []domain.DailyBar) error {
	if db == nil {
		return errors.New("duckdb is nil")
	}
	return withDailyWriteTransaction(ctx, db, func(conn *sql.Conn) error {
		return mergeDailyBarsOnConn(ctx, conn, bars, ingestRunID, "daily_ohlcv")
	})
}

func validateDailyBarKeys(bars []domain.DailyBar, source string) error {
	for i, bar := range bars {
		if bar.InstrumentID <= 0 {
			return fmt.Errorf("bar %d: instrument ID must be positive", i)
		}
		if bar.TradeDate.IsZero() {
			return fmt.Errorf("bar %d: trade date is required", i)
		}
		if bar.Source != source {
			return fmt.Errorf("bar %d: source differs from ingest run", i)
		}
	}
	return nil
}

// withDailyWriteTransaction owns the dedicated connection required by DuckDB's
// Appender. Callers may compose canonical bar merge, validation evidence and
// checkpoint changes inside the same transaction. A callback error rolls back
// every effect before the connection is returned to the pool.
func withDailyWriteTransaction(ctx context.Context, db *sql.DB, fn func(*sql.Conn) error) error {
	if db == nil {
		return errors.New("duckdb is nil")
	}
	conn, err := db.Conn(ctx)
	if err != nil {
		return fmt.Errorf("acquire daily-bar connection: %w", err)
	}
	defer conn.Close()
	if _, err := conn.ExecContext(ctx, `DROP TABLE IF EXISTS temp.main.`+dailyStageTable); err != nil {
		return fmt.Errorf("cleanup daily staging table: %w", err)
	}
	if _, err := conn.ExecContext(ctx, `BEGIN TRANSACTION`); err != nil {
		return fmt.Errorf("begin daily write transaction: %w", err)
	}
	committed := false
	defer func() {
		if !committed {
			_, _ = conn.ExecContext(context.Background(), `ROLLBACK`)
		}
		_, _ = conn.ExecContext(context.Background(), `DROP TABLE IF EXISTS temp.main.`+dailyStageTable)
	}()

	if err := fn(conn); err != nil {
		return err
	}
	if _, err := conn.ExecContext(ctx, `COMMIT`); err != nil {
		return fmt.Errorf("commit daily write transaction: %w", err)
	}
	committed = true
	return nil
}

// mergeDailyBarsOnConn requires an active transaction on conn. It bulk-appends
// into a connection-local temporary table and performs one set-based upsert.
func mergeDailyBarsOnConn(ctx context.Context, conn *sql.Conn, bars []domain.DailyBar, ingestRunID int64, dataset string) error {
	if ingestRunID <= 0 {
		return errors.New("ingest run ID must be positive")
	}
	var source string
	if err := conn.QueryRowContext(ctx, `SELECT source FROM meta.ingest_run
		WHERE ingest_run_id=? AND dataset=? AND status='running'`, ingestRunID, dataset).Scan(&source); err != nil {
		return fmt.Errorf("require active %s run %d: %w", dataset, ingestRunID, err)
	}
	if len(bars) == 0 {
		return nil
	}
	if err := validateDailyBarKeys(bars, source); err != nil {
		return err
	}
	if err := stageDailyBars(ctx, conn, bars, ingestRunID); err != nil {
		return err
	}

	// Compare at storage precision. A new acquisition can share a price version,
	// while A → B → A must preserve both intervening revisions and their times.
	_, err := conn.ExecContext(ctx, `
		CREATE OR REPLACE TEMP TABLE `+dailyStageTable+` AS
		WITH typed AS (
			SELECT instrument_id,trade_date,source,open::DECIMAL(20,6) AS open,high::DECIMAL(20,6) AS high,
				low::DECIMAL(20,6) AS low,close::DECIMAL(20,6) AS close,volume,amount::DECIMAL(30,6) AS amount,
				up_count,down_count,ingest_run_id
			FROM temp.main.`+dailyStageTable+`
		), compared AS (
			SELECT s.*,
				d.ingest_run_id AS last_run, d.version_id AS old_version,
				row(s.open,s.high,s.low,s.close,s.volume,s.amount,s.up_count,s.down_count)
				IS DISTINCT FROM row(d.open,d.high,d.low,d.close,d.volume,d.amount,d.up_count,d.down_count) AS changed
			FROM typed s LEFT JOIN market.ohlcv_daily d USING(instrument_id,trade_date,source)
		)
		SELECT *, nextval('meta.daily_receipt_id_seq') AS observation_id
		FROM compared WHERE changed OR last_run IS DISTINCT FROM ingest_run_id;

		INSERT INTO market.ohlcv_archive
		SELECT d.instrument_id,d.trade_date,d.source,d.open,d.high,d.low,d.close,d.volume,d.amount,d.up_count,d.down_count,d.version_id
		FROM market.ohlcv_daily d JOIN temp.main.`+dailyStageTable+` s USING(instrument_id,trade_date,source)
		WHERE s.changed;

		INSERT INTO meta.daily_receipt(observation_id,version_id,ingest_run_id)
		SELECT observation_id,IF(changed,observation_id,old_version),ingest_run_id FROM temp.main.`+dailyStageTable+`;

		INSERT INTO market.ohlcv_daily BY NAME
		SELECT instrument_id,trade_date,source,open,high,low,close,volume,amount,up_count,down_count,
			IF(changed,observation_id,old_version) AS version_id,? AS history_synced,ingest_run_id
		FROM temp.main.`+dailyStageTable+`
		ON CONFLICT (instrument_id,trade_date,source) DO UPDATE SET
			open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,
			volume=excluded.volume,amount=excluded.amount,up_count=excluded.up_count,down_count=excluded.down_count,
			version_id=excluded.version_id,history_synced=ohlcv_daily.history_synced OR excluded.history_synced,
			ingest_run_id=excluded.ingest_run_id,ingested_at=now()`, dataset == "daily_ohlcv")
	if err != nil {
		return fmt.Errorf("merge daily bars and receipts: %w", err)
	}
	if _, err := conn.ExecContext(ctx, `DROP TABLE temp.main.`+dailyStageTable); err != nil {
		return fmt.Errorf("drop daily staging table: %w", err)
	}
	return nil
}

func appendDailyStage(ctx context.Context, conn *sql.Conn, bars []domain.DailyBar, ingestRunID int64) error {
	return conn.Raw(func(raw any) error {
		driverConn, ok := raw.(driver.Conn)
		if !ok {
			return errors.New("duckdb raw connection does not implement driver.Conn")
		}
		appender, err := duckdbgo.NewAppender(driverConn, "temp", "main", dailyStageTable)
		if err != nil {
			return fmt.Errorf("create daily staging appender: %w", err)
		}
		for _, bar := range bars {
			if err := appender.AppendRow(
				bar.InstrumentID,
				bar.TradeDate,
				bar.Open,
				bar.High,
				bar.Low,
				bar.Close,
				bar.Volume,
				bar.Amount,
				bar.UpCount,
				bar.DownCount,
				bar.Source,
				ingestRunID,
			); err != nil {
				_ = appender.Clear()
				_ = appender.Close()
				return fmt.Errorf("append daily staging row for instrument %d on %s: %w", bar.InstrumentID, bar.TradeDate.Format("2006-01-02"), err)
			}
		}
		if err := appender.CloseWithCancel(ctx); err != nil {
			return fmt.Errorf("flush daily staging appender: %w", err)
		}
		return nil
	})
}

// stageDailyBars is shared by full-history projection and bounded quote evidence.
func stageDailyBars(ctx context.Context, conn *sql.Conn, bars []domain.DailyBar, ingestRunID int64) error {
	if _, err := conn.ExecContext(ctx, `DROP TABLE IF EXISTS temp.main.`+dailyStageTable); err != nil {
		return fmt.Errorf("cleanup daily staging table: %w", err)
	}
	if _, err := conn.ExecContext(ctx, `
		CREATE TEMP TABLE `+dailyStageTable+` (
			instrument_id BIGINT NOT NULL,
			trade_date DATE NOT NULL,
			open DOUBLE,
			high DOUBLE,
			low DOUBLE,
			close DOUBLE,
			volume BIGINT,
			amount DOUBLE,
			up_count BIGINT,
			down_count BIGINT,
			source VARCHAR NOT NULL,
			ingest_run_id BIGINT NOT NULL,
			PRIMARY KEY(instrument_id,trade_date,source)
		)
	`); err != nil {
		return fmt.Errorf("create daily staging table: %w", err)
	}
	if err := appendDailyStage(ctx, conn, bars, ingestRunID); err != nil {
		return err
	}

	return nil
}

// CommitQuoteWindow makes window prices visible together with their terminal run.
func CommitQuoteWindow(ctx context.Context, db *sql.DB, runID int64, bars []domain.DailyBar, runErr error) error {
	if len(bars) == 0 {
		return errors.New("empty quote window")
	}
	status := IngestRunCompleted
	if runErr != nil {
		status = IngestRunPartial
	}
	return withDailyWriteTransaction(ctx, db, func(conn *sql.Conn) error {
		if err := mergeDailyBarsOnConn(ctx, conn, bars, runID, "valuation_quote_window"); err != nil {
			return err
		}
		return finishIngestRun(ctx, conn, runID, status, nil, runErr)
	})
}
