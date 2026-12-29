package duckdb

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/yinhm/alphalake/internal/source/safe"
)

// Decimal strings reach DuckDB without a JSON floating point conversion.
// Shanghai midnight carries the fixing date, not an intraday availability claim.
const fxBatch = `WITH incoming AS (
 SELECT ?::BIGINT AS release_id, ?::BIGINT AS artifact_id, r.source_locator, r.raw_value,
        (r.date || 'T00:00:00+08:00')::TIMESTAMPTZ AS observed_at, r.value::DECIMAL(38,12) AS value,
        'CNY_per_100_' || r.currency AS raw_unit, r.currency AS base_currency, 'CNY' AS quote_currency,
        'date' AS time_precision, 'Asia/Shanghai' AS source_timezone,
        'cfets_central_parity_safe' AS fixing_code, 'midpoint' AS rate_type
 FROM (SELECT unnest(from_json_strict(?, '[{"date":"VARCHAR","currency":"VARCHAR","raw_value":"VARCHAR","value":"VARCHAR","source_locator":"VARCHAR"}]')) r)
) `

func PublishFX(ctx context.Context, db *sql.DB, runID, artifactID int64, parserHash string, s safe.Snapshot) (int64, bool, error) {
	if err := safe.Validate(s); err != nil {
		return 0, false, err
	}
	batch, err := json.Marshal(s.Observations)
	if err != nil {
		return 0, false, err
	}
	p, err := beginReferencePublication(ctx, db, runID, artifactID, referenceInput{Source: safe.Source, Dataset: safe.Dataset, URL: safe.WindowURL(s.Start, s.End), Date: s.ObservationDate, SHA: s.SHA256, ParserVersion: s.ParserVersion, Runtime: s.Runtime, Normalization: "100-fx-to-cny-v2", ParserHash: parserHash})
	if err != nil {
		return 0, false, err
	}
	defer p.tx.Rollback()
	if p.existing {
		var unchanged bool
		err = p.tx.QueryRowContext(ctx, fxBatch+`, stored AS (
 SELECT release_id,artifact_id,source_locator,raw_value,observed_at,value,raw_unit,base_currency,quote_currency,time_precision,source_timezone,fixing_code,rate_type FROM market.fx_rate WHERE release_id=?)
 SELECT (SELECT count(*) FROM stored) = ? AND NOT EXISTS (
 SELECT * FROM incoming EXCEPT SELECT * FROM stored)`, p.id, artifactID, string(batch), p.id, len(s.Observations)).Scan(&unchanged)
		if err != nil {
			return 0, false, err
		}
		if !unchanged {
			return 0, false, errors.New("published FX interpretation changed")
		}
	} else {
		// A new window may add fixings, never silently revise or omit an old one.
		var day, ccy, old, next string
		err = p.tx.QueryRowContext(ctx, fxBatch+`
 SELECT strftime(o.observed_at AT TIME ZONE 'Asia/Shanghai','%Y-%m-%d'),o.base_currency,o.value::VARCHAR,coalesce(i.value::VARCHAR,'missing')
 FROM market.fx_rate o JOIN meta.dataset_release r USING(release_id)
 LEFT JOIN incoming i ON i.observed_at=o.observed_at AND i.base_currency=o.base_currency
 WHERE r.source=? AND r.dataset=? AND o.observed_at BETWEEN ?::TIMESTAMPTZ AND ?::TIMESTAMPTZ
 AND o.value IS DISTINCT FROM i.value ORDER BY 1,2 LIMIT 1`, p.id, artifactID, string(batch), safe.Source, safe.Dataset, s.Start+"T00:00:00+08:00", s.End+"T00:00:00+08:00").Scan(&day, &ccy, &old, &next)
		if err == nil {
			return 0, false, fmt.Errorf("SAFE conflict %s %s: %s / %s", day, ccy, old, next)
		}
		if !errors.Is(err, sql.ErrNoRows) {
			return 0, false, err
		}
		if _, err = p.tx.ExecContext(ctx, fxBatch+`INSERT INTO market.fx_rate BY NAME SELECT * FROM incoming`, p.id, artifactID, string(batch)); err != nil {
			return 0, false, err
		}
	}
	return p.finish(ctx)
}

// Use the same calendar alignment from SQL and the CLI. Keep the actual release
// and fixing date, including when the last fixing precedes the requested range.
const fxCalendarSQL = `CREATE MACRO market.fx_rates_for_dates(first_day_arg,last_day_arg,known_at := NULL) AS TABLE (
WITH eligible AS (
 SELECT (o.observed_at AT TIME ZONE 'Asia/Shanghai')::DATE AS fixing_date, o.base_currency,
        CASE WHEN o.raw_unit='CNY_per_100_'||o.base_currency AND o.source_timezone='Asia/Shanghai'
             AND o.time_precision='date' AND o.value*100=o.raw_value::DECIMAL(38,12)
             THEN o.value ELSE error('invalid SAFE units or normalization') END AS value,
        o.release_id, o.artifact_id, o.raw_value, o.raw_unit, o.source_locator, o.fixing_code, o.rate_type
 FROM market.fx_rate o JOIN meta.dataset_release r USING(release_id)
 JOIN meta.dataset_release_artifact l ON l.release_id=r.release_id AND l.artifact_id=o.artifact_id AND l.role='data'
 JOIN meta.checkpoint c ON c.source=r.source AND c.dataset=r.dataset AND c.checkpoint_key=r.content_key AND c.checkpoint_value=r.release_id::VARCHAR
 JOIN meta.ingest_run ir ON ir.ingest_run_id=r.ingest_run_id AND ir.status='completed' AND ir.finished_at IS NOT NULL
 WHERE r.source='` + safe.Source + `' AND r.dataset='` + safe.Dataset + `' AND o.base_currency IN ('HKD','USD') AND o.quote_currency='CNY'
 AND o.fixing_code='cfets_central_parity_safe' AND o.rate_type='midpoint'
 AND (known_at::TIMESTAMPTZ IS NULL OR greatest(r.available_at,r.recorded_at,ir.finished_at)<=known_at::TIMESTAMPTZ)
), chosen AS (
 SELECT * REPLACE (CASE WHEN min(value) OVER w=max(value) OVER w THEN value::VARCHAR ELSE error('conflicting SAFE rates') END AS value)
 FROM eligible WHERE fixing_date <= last_day_arg::DATE
 WINDOW w AS (PARTITION BY fixing_date,base_currency)
 QUALIFY row_number() OVER (PARTITION BY fixing_date,base_currency ORDER BY release_id)=1
), requested AS (
 SELECT d::DATE AS day, c.base_currency FROM generate_series(first_day_arg::DATE,last_day_arg::DATE,INTERVAL 1 DAY) t(d)
 CROSS JOIN (VALUES ('HKD'),('USD')) c(base_currency)
)
SELECT d.day,d.base_currency,'CNY' AS quote_currency,q.* EXCLUDE (base_currency),
       d.day-q.fixing_date AS age_days,
       CASE WHEN q.fixing_date IS NULL THEN 'missing' WHEN q.fixing_date=d.day THEN 'same_day' ELSE 'carried_forward' END AS status
FROM requested d ASOF LEFT JOIN chosen q ON d.base_currency=q.base_currency AND d.day>=q.fixing_date
);`

func FXRates(ctx context.Context, db *sql.DB, from, to time.Time, asOf *time.Time) (json.RawMessage, error) {
	var result string
	err := db.QueryRowContext(ctx, `SELECT coalesce(to_json(list(t ORDER BY day,base_currency))::VARCHAR,'[]')
 FROM market.fx_rates_for_dates(?, ?, known_at := ?::TIMESTAMPTZ) t`, from.Format(time.DateOnly), to.Format(time.DateOnly), asOf).Scan(&result)
	return json.RawMessage(result), err
}
