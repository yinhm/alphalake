package duckdb

import (
	"context"
	"database/sql"
	"fmt"
	"strings"
)

// UpgradeDailyBars converts an unpublished schema60 copy in one transaction.
func UpgradeDailyBars(ctx context.Context, db *sql.DB) error {
	version, err := CurrentSchemaVersion(ctx, db)
	if err != nil {
		return err
	}
	if version != 60 {
		return fmt.Errorf("daily upgrade requires schema60, got %d", version)
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()

	// Never discard legacy rows without an exact, tracked acquisition.
	var missing int
	if err = tx.QueryRowContext(ctx, `SELECT count(*) FROM market.ohlcv_daily b
		WHERE b.source_record_id IS NOT NULL OR b.artifact_id IS NOT NULL
		   OR NOT EXISTS (SELECT 1 FROM market.daily_observation a
			 WHERE a.instrument_id=b.instrument_id AND a.trade_date=b.trade_date AND a.source=b.source
			 AND a.ingest_run_id=b.ingest_run_id AND a.recorded_at=b.ingested_at
			 AND row(a.open,a.high,a.low,a.close,a.volume,a.amount,a.up_count,a.down_count)
			 IS NOT DISTINCT FROM row(b.open,b.high,b.low,b.close,b.volume,b.amount,b.up_count,b.down_count))`).Scan(&missing); err != nil {
		return err
	}
	if missing != 0 {
		return fmt.Errorf("%d historical bars lack an exact receipt or carry separate evidence", missing)
	}
	var next int64
	if err = tx.QueryRowContext(ctx, `SELECT greatest(coalesce(max(observation_id),0),
		(SELECT last_value FROM duckdb_sequences() WHERE database_name=current_database()
		 AND schema_name='market' AND sequence_name='daily_observation_id_seq'))+1 FROM market.daily_observation`).Scan(&next); err != nil {
		return err
	}
	if _, err = tx.ExecContext(ctx, `CREATE TEMP TABLE _history AS
		SELECT instrument_id,trade_date,source FROM market.ohlcv_daily;
		DROP TABLE market.ohlcv_daily;`+dailyPricesSQL+strings.Replace(dailySQL, "START 1;", fmt.Sprintf("START %d;", next), 1)); err != nil {
		return err
	}

	// Keep each security together and bound the wide window sort on small hosts.
	for part := 0; part < 32; part++ {
		_, err = tx.ExecContext(ctx, `CREATE OR REPLACE TEMP TABLE _batch AS
			WITH evidence AS (
				SELECT o.*,r.status IN ('completed','partial') AND r.finished_at IS NOT NULL AS usable,
					min(observation_id) OVER(PARTITION BY instrument_id,trade_date,o.source,
						open,high,low,close,volume,amount,up_count,down_count) AS version_id
				FROM market.daily_observation o JOIN meta.ingest_run r USING(ingest_run_id)
				WHERE o.source=r.source AND r.dataset IN ('daily_ohlcv','valuation_quote_window')
					AND hash(o.instrument_id)%32=?)
			SELECT *,first_value(IF(usable,observation_id,NULL)) OVER (
				PARTITION BY instrument_id,trade_date,source ORDER BY usable DESC,recorded_at DESC,observation_id DESC
			) AS current_id FROM evidence`, part)
		if err != nil {
			return err
		}
		if _, err = tx.ExecContext(ctx, `INSERT INTO meta.daily_receipt
			SELECT observation_id,version_id,ingest_run_id,recorded_at FROM _batch;
			INSERT INTO market.ohlcv_daily
			SELECT b.instrument_id,b.trade_date,b.source,open,high,low,close,volume,amount,up_count,down_count,
				version_id,h.instrument_id IS NOT NULL,ingest_run_id,recorded_at
			FROM _batch b LEFT JOIN _history h USING(instrument_id,trade_date,source)
			WHERE observation_id=current_id;
			INSERT INTO market.ohlcv_archive
			SELECT instrument_id,trade_date,source,open,high,low,close,volume,amount,up_count,down_count,version_id
			FROM _batch QUALIFY observation_id=version_id AND NOT bool_or(observation_id IS NOT DISTINCT FROM current_id)
				OVER (PARTITION BY version_id)`); err != nil {
			return err
		}
	}
	var same bool
	if err = tx.QueryRowContext(ctx, `SELECT
		(SELECT count(*) FROM _history)=(SELECT count(*) FROM market.ohlcv_daily WHERE history_synced)
		AND (SELECT row(count(*),bit_xor(hash(o))) FROM market.daily_observation o)
		IS NOT DISTINCT FROM (SELECT row(count(*),bit_xor(hash(o))) FROM market.quote_evidence o)`).Scan(&same); err != nil {
		return err
	}
	if !same {
		return fmt.Errorf("daily upgrade changed history coverage or acquisition evidence")
	}
	if _, err = tx.ExecContext(ctx, `DROP TABLE _batch; DROP TABLE _history;
		DROP TABLE market.daily_observation; DROP SEQUENCE market.daily_observation_id_seq;
		INSERT INTO meta.schema_version(version,description) VALUES(61,'Unified unadjusted daily bars and acquisition lineage')`); err != nil {
		return err
	}
	return tx.Commit()
}
