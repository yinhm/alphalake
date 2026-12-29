package duckdb

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"time"
)

type RecentIngestRun struct {
	RunID      int64      `json:"run_id"`
	Source     string     `json:"source"`
	Dataset    string     `json:"dataset"`
	Status     string     `json:"status"`
	StartedAt  time.Time  `json:"started_at"`
	FinishedAt *time.Time `json:"finished_at"`
}

type FinancialCoverage struct {
	Period       string `json:"period"`
	Source       int    `json:"source_instruments"`
	Materialized int    `json:"projected_instruments"`
}

type OperationalStatus struct {
	Financial           FinancialCoverage
	LatestQuote         string
	LatestDaily         string
	SchemaVersion       int
	LatestSchemaVersion int
	ValidationFailures  int
	Checkpoints         int
	RecentRuns          []RecentIngestRun
}

// ReadOperationalStatus inspects an existing AlphaLake database without
// changing schemas. This lets the CLI report unsupported schema versions instead
// of silently mutating the database as a side effect of a status command.
func ReadOperationalStatus(ctx context.Context, db *sql.DB, recentLimit int) (OperationalStatus, error) {
	var out OperationalStatus
	if db == nil {
		return out, errors.New("duckdb is nil")
	}
	if recentLimit < 0 {
		return out, errors.New("recent run limit must be non-negative")
	}
	out.LatestSchemaVersion = SchemaVersion
	var err error
	out.SchemaVersion, err = CurrentSchemaVersion(ctx, db)
	if err != nil {
		return out, err
	}
	if out.SchemaVersion != SchemaVersion {
		return out, nil
	}

	if err := db.QueryRowContext(ctx, `
		SELECT count(*) FROM meta.validation_result WHERE passed=false
	`).Scan(&out.ValidationFailures); err != nil {
		return out, fmt.Errorf("count validation failures: %w", err)
	}
	if err := db.QueryRowContext(ctx, `
		SELECT count(*) FROM meta.checkpoint
	`).Scan(&out.Checkpoints); err != nil {
		return out, fmt.Errorf("count checkpoints: %w", err)
	}
	// Count distinct resolved equities, not rows across package revisions.
	if err := db.QueryRowContext(ctx, `WITH records AS (
 SELECT r.source_record_id,r.instrument_id,r.report_period FROM fundamental.source_record r JOIN core.instrument i USING(instrument_id)
 WHERE i.exchange_mic IN ('XSHG','XSHE') AND i.instrument_type='equity' AND i.currency='CNY')
 SELECT coalesce(cast(max(r.report_period) as varchar),''),count(distinct r.instrument_id),count(distinct s.instrument_id)
 FROM records r LEFT JOIN fundamental.statement_snapshot s USING(source_record_id,instrument_id,report_period)
 WHERE r.report_period=(SELECT max(report_period) FROM records)`).Scan(&out.Financial.Period, &out.Financial.Source, &out.Financial.Materialized); err != nil {
		return out, err
	}
	if err := db.QueryRowContext(ctx, `SELECT coalesce(cast(max(trade_date) as varchar),'') FROM market.ohlcv_daily JOIN core.instrument i USING(instrument_id)
 WHERE i.exchange_mic IN ('XSHG','XSHE') AND i.currency='CNY' AND i.instrument_type='equity' AND source='tdx' AND history_synced AND "close" IS NOT NULL`).Scan(&out.LatestDaily); err != nil {
		return out, err
	}
	if err := db.QueryRowContext(ctx, `SELECT coalesce(cast(max(o.trade_date) as varchar),'')
 FROM market.quote_evidence o JOIN core.instrument i USING(instrument_id) JOIN meta.ingest_run r USING(ingest_run_id)
 WHERE i.exchange_mic IN ('XSHG','XSHE') AND i.currency='CNY' AND i.instrument_type='equity'
 AND o.source='tdx' AND r.source='tdx' AND r.dataset IN ('daily_ohlcv','valuation_quote_window')
 AND r.status IN ('completed','partial') AND o.close>0 AND o.recorded_at<=now() AND r.finished_at<=now()
 AND r.started_at>=((o.trade_date::TIMESTAMP+INTERVAL 15 HOUR) AT TIME ZONE 'Asia/Shanghai')`).Scan(&out.LatestQuote); err != nil {
		return out, err
	}
	if recentLimit == 0 {
		return out, nil
	}

	rows, err := db.QueryContext(ctx, `
		SELECT ingest_run_id, source, dataset, status, started_at, finished_at
		FROM meta.ingest_run
		ORDER BY started_at DESC, ingest_run_id DESC
		LIMIT ?
	`, recentLimit)
	if err != nil {
		return out, fmt.Errorf("query recent ingest runs: %w", err)
	}
	defer rows.Close()
	for rows.Next() {
		var run RecentIngestRun
		var finished sql.NullTime
		if err := rows.Scan(&run.RunID, &run.Source, &run.Dataset, &run.Status, &run.StartedAt, &finished); err != nil {
			return out, fmt.Errorf("scan recent ingest run: %w", err)
		}
		if finished.Valid {
			t := finished.Time
			run.FinishedAt = &t
		}
		out.RecentRuns = append(out.RecentRuns, run)
	}
	if err := rows.Err(); err != nil {
		return out, fmt.Errorf("iterate recent ingest runs: %w", err)
	}
	return out, nil
}
