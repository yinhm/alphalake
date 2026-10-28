package duckdb

import (
	"context"
	"database/sql"
	"fmt"
	"time"
)

// UpgradeStatementRuns converts only an unpublished schema59 copy. A failed
// conversion remains unsupported; the original and its evidence stay intact.
func UpgradeStatementRuns(ctx context.Context, db *sql.DB) error {
	version, err := CurrentSchemaVersion(ctx, db)
	if err != nil {
		return err
	}
	if version != 59 {
		return fmt.Errorf("statement lineage upgrade requires schema59, got %d", version)
	}
	db.SetMaxOpenConns(1)
	var orphaned int
	if err = db.QueryRowContext(ctx, `SELECT count(*) FROM fundamental.statement_field_run l LEFT JOIN fundamental.source_record r USING(source_record_id) WHERE r.source_record_id IS NULL`).Scan(&orphaned); err != nil {
		return err
	}
	if orphaned != 0 {
		return fmt.Errorf("lineage without source records: %d", orphaned)
	}
	rows, err := db.QueryContext(ctx, `SELECT DISTINCT report_period FROM fundamental.source_record ORDER BY report_period`)
	if err != nil {
		return err
	}
	var periods []time.Time
	for rows.Next() {
		var p time.Time
		if err = rows.Scan(&p); err != nil {
			rows.Close()
			return err
		}
		periods = append(periods, p)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return err
	}
	if _, err = db.ExecContext(ctx, `CREATE TABLE fundamental.statement_run(source_record_id BIGINT NOT NULL,ingest_run_id BIGINT NOT NULL,canonical_fields VARCHAR[] NOT NULL,PRIMARY KEY(source_record_id,ingest_run_id))`); err != nil {
		return err
	}
	for _, period := range periods {
		tx, e := db.BeginTx(ctx, nil)
		if e != nil {
			return e
		}
		_, e = tx.ExecContext(ctx, `INSERT INTO fundamental.statement_run
 SELECT l.source_record_id,l.ingest_run_id,list(l.canonical_field ORDER BY l.canonical_field)
 FROM fundamental.statement_field_run l JOIN fundamental.source_record r USING(source_record_id) WHERE r.report_period=? GROUP BY l.source_record_id,l.ingest_run_id`, period)
		var differences int
		if e == nil {
			e = tx.QueryRowContext(ctx, `WITH old AS (SELECT l.* FROM fundamental.statement_field_run l JOIN fundamental.source_record r USING(source_record_id) WHERE r.report_period=?),
 new AS (SELECT l.source_record_id,unnest(l.canonical_fields) AS canonical_field,l.ingest_run_id FROM fundamental.statement_run l JOIN fundamental.source_record r USING(source_record_id) WHERE r.report_period=?)
 SELECT count(*) FROM ((SELECT * FROM old EXCEPT SELECT * FROM new) UNION ALL (SELECT * FROM new EXCEPT SELECT * FROM old))`, period, period).Scan(&differences)
		}
		if e == nil && differences != 0 {
			e = fmt.Errorf("%s: changed %d lineage entries", period.Format("2006-01-02"), differences)
		}
		if e != nil {
			tx.Rollback()
			return e
		}
		if e = tx.Commit(); e != nil {
			return e
		}
		if _, e = db.ExecContext(ctx, `CHECKPOINT`); e != nil {
			return e
		}
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err = tx.ExecContext(ctx, `DROP TABLE fundamental.statement_field_run; INSERT INTO meta.schema_version(version,description) VALUES(60,'Report-level shared financial value lineage')`); err != nil {
		return err
	}
	fields, err := loadSnapshotFields(ctx, tx)
	if err != nil {
		return err
	}
	query, err := snapshotObservationQueries(fields)
	if err != nil {
		return err
	}
	if _, err = tx.ExecContext(ctx, query); err != nil {
		return err
	}
	return tx.Commit()
}
