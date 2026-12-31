package duckdb

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	duckdbgo "github.com/duckdb/duckdb-go/v2"
	"github.com/yinhm/alphalake/internal/domain"
)

const dailyStageTable = "_alphalake_daily_stage"

const dailyRetryPrefix = "quarantine_from:"

func DailyRetryKey(id int64) string { return fmt.Sprintf("%s%d", dailyRetryPrefix, id) }

type DailyBoundary struct {
	From time.Time
	Err  error
}

// DailyBoundaries reads both retry and history dates in one snapshot. A bad
// checkpoint blocks only its own instrument, including when it has no history.
func DailyBoundaries(ctx context.Context, db *sql.DB, source string, ids []int64) (map[int64]DailyBoundary, error) {
	if db == nil || source == "" {
		return nil, errors.New("daily boundaries require database and source")
	}
	out := make(map[int64]DailyBoundary, len(ids))
	if len(ids) == 0 {
		return out, nil
	}
	raw, _ := json.Marshal(ids)
	rows, err := db.QueryContext(ctx, `
 WITH selected AS (SELECT unnest(?::BIGINT[]) AS instrument_id),
 history AS (SELECT instrument_id,max(trade_date) AS latest FROM market.ohlcv_daily
    WHERE history_synced AND source=? AND instrument_id IN (FROM selected) GROUP BY instrument_id)
 SELECT s.instrument_id,h.latest,c.checkpoint_value
 FROM selected s LEFT JOIN history h USING(instrument_id)
 LEFT JOIN meta.checkpoint c ON c.source=? AND c.dataset='daily_ohlcv'
     AND c.checkpoint_key=?||s.instrument_id`, string(raw), source, source, dailyRetryPrefix)
	if err != nil {
		return nil, fmt.Errorf("read daily boundaries: %w", err)
	}
	defer rows.Close()
	for rows.Next() {
		var id int64
		var latest sql.NullTime
		var retry sql.NullString
		if err := rows.Scan(&id, &latest, &retry); err != nil {
			return nil, err
		}
		b := DailyBoundary{From: latest.Time}
		if retry.Valid {
			day, e := time.Parse(time.DateOnly, retry.String)
			if e != nil {
				b.Err = fmt.Errorf("parse daily quarantine checkpoint for %d: %w", id, e)
			} else if !latest.Valid || day.Before(b.From) {
				b.From = day
			}
		}
		out[id] = b
	}
	return out, rows.Err()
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

	// The benchmark feed reports index points without share or turnover units.
	if source == "csindex" || source == "hsi" {
		if _, err := conn.ExecContext(ctx, "UPDATE temp.main."+dailyStageTable+" SET open=NULL,high=NULL,low=NULL,volume=NULL,amount=NULL,up_count=NULL,down_count=NULL"); err != nil {
			return err
		}
	}
	if source == "tencent" {
		if _, err := conn.ExecContext(ctx, `UPDATE temp.main.`+dailyStageTable+`
			SET volume=NULL,amount=NULL,up_count=NULL,down_count=NULL`); err != nil {
			return fmt.Errorf("stage benchmark changes: %w", err)
		}
	}

	// Compare at storage precision. A new acquisition can share a price version,
	// while A → B → A must preserve both intervening revisions and their times.
	_, err := conn.ExecContext(ctx, `
		CREATE OR REPLACE TEMP TABLE `+dailyStageTable+` AS
		WITH typed AS (
			SELECT instrument_id,trade_date,source,open::DECIMAL(18,6) AS open,high::DECIMAL(18,6) AS high,
				low::DECIMAL(18,6) AS low,close::DECIMAL(18,6) AS close,volume,amount::DECIMAL(30,6) AS amount,
				up_count,down_count,ingest_run_id
			FROM temp.main.`+dailyStageTable+`
		), compared AS (
			SELECT s.*,
				d.source AS prior_source, d.ingest_run_id AS last_run, d.version_id AS old_version,
				row(s.open,s.high,s.low,s.close,s.volume,s.amount,s.up_count,s.down_count)
				IS DISTINCT FROM row(d.open,d.high,d.low,d.close,d.volume,d.amount,d.up_count,d.down_count) AS changed
			FROM typed s LEFT JOIN market.ohlcv_daily d USING(instrument_id,trade_date)
		)
		SELECT *, nextval('meta.daily_receipt_id_seq') AS observation_id
		FROM compared WHERE CASE WHEN prior_source<>source THEN
			error('daily price source conflict for '||instrument_id||' on '||trade_date||': '||prior_source||' vs '||source)
			WHEN source IN ('tencent','csindex','hsi') THEN changed -- replays include every past benchmark window
			ELSE changed OR last_run IS DISTINCT FROM ingest_run_id END;

		INSERT INTO market.ohlcv_archive
		SELECT d.instrument_id,d.trade_date,d.source,d.open,d.high,d.low,d.close,d.volume,d.amount,d.up_count,d.down_count,d.version_id
		FROM market.ohlcv_daily d JOIN temp.main.`+dailyStageTable+` s USING(instrument_id,trade_date)
		WHERE s.changed;

		INSERT INTO meta.daily_receipt(observation_id,version_id,ingest_run_id)
		SELECT observation_id,IF(changed,observation_id,old_version),ingest_run_id FROM temp.main.`+dailyStageTable+`;

		INSERT INTO market.ohlcv_daily BY NAME
		SELECT instrument_id,trade_date,source,open,high,low,close,volume,amount,up_count,down_count,
			IF(changed,observation_id,old_version) AS version_id,? AS history_synced,ingest_run_id
		FROM temp.main.`+dailyStageTable+`
		ORDER BY instrument_id,trade_date
		ON CONFLICT (instrument_id,trade_date) DO UPDATE SET
			open=excluded.open,high=excluded.high,low=excluded.low,close=excluded.close,
			volume=excluded.volume,amount=excluded.amount,up_count=excluded.up_count,down_count=excluded.down_count,
			version_id=excluded.version_id,history_synced=ohlcv_daily.history_synced OR excluded.history_synced,
			ingest_run_id=excluded.ingest_run_id,ingested_at=now()`, dataset == "daily_ohlcv" || dataset == "hk_prices" || strings.HasPrefix(dataset, "hk_prices:"))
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
			PRIMARY KEY(instrument_id,trade_date)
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
