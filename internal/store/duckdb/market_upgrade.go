package duckdb

import (
	"context"
	"database/sql"
	_ "embed"
	"fmt"

	"github.com/yinhm/alphalake/internal/source/futu"
)

//go:embed futu_stage.sql
var futuStageSQL string

//go:embed futu_publish.sql
var futuPublishSQL string

// UpgradeMarketModel only runs on an unpublished, checkpointed copy.
func UpgradeMarketModel(ctx context.Context, db *sql.DB) error {
	v, err := CurrentSchemaVersion(ctx, db)
	if err != nil {
		return err
	}
	if v != 61 && v != 62 {
		return fmt.Errorf("market upgrade requires schema61/62, got %d", v)
	}
	root, err := FinancialArchiveRoot(ctx, db)
	if err != nil {
		return err
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err = tx.ExecContext(ctx, fieldUnitsSQL+crossMarketSQL); err != nil {
		return err
	}
	if v == 62 {
		if err = migrateTracking(ctx, tx, root); err != nil {
			return err
		}
	}
	fields, err := loadSnapshotFields(ctx, tx)
	if err != nil {
		return err
	}
	queries, err := snapshotObservationQueries(fields)
	if err != nil {
		return err
	}
	if _, err = tx.ExecContext(ctx, queries+financialQueriesSQL+`INSERT INTO meta.schema_version(version,description) VALUES (63,'Shared market, fiscal report and watchlist model')`); err != nil {
		return err
	}
	return tx.Commit()
}

func migrateTracking(ctx context.Context, tx *sql.Tx, root string) error {
	var n int
	if err := tx.QueryRowContext(ctx, `SELECT count(*) FROM core.hk_tracking`).Scan(&n); err != nil {
		return err
	}
	if n > 0 {
		stocks, err := futu.Universe(root)
		if err != nil {
			return err
		}
		var run int64
		if err = tx.QueryRowContext(ctx, `SELECT min(ingest_run_id) FROM fundamental.futu_statement`).Scan(&run); err != nil {
			return err
		}
		if _, err = trackSouthbound(ctx, tx, root, stocks, run, false); err != nil {
			return err
		}
	}
	var bad bool
	err := tx.QueryRowContext(ctx, `SELECT EXISTS(
 SELECT 1 FROM core.hk_tracking h FULL JOIN (SELECT * FROM classification.watchlist WHERE list_code='southbound_100' AND provider='futu') w USING(instrument_id)
 WHERE h.code IS NULL OR w.symbol IS NULL OR w.symbol<>'HK.'||h.code OR h.research_group<>w.group_name OR h.membership_date<>w.effective_from OR h.membership_sha256<>?)
 OR EXISTS(SELECT instrument_id FROM fundamental.futu_statement UNION SELECT instrument_id FROM market.futu_rehab EXCEPT SELECT instrument_id FROM core.hk_tracking)`, futu.MembershipSHA).Scan(&bad)
	if err != nil {
		return err
	}
	if bad {
		return fmt.Errorf("unmatched schema62 identity or watchlist")
	}
	if _, err = tx.ExecContext(ctx, futuStageSQL); err != nil {
		return err
	}
	// Re-read original pages before removing the legacy inline items. Compare every value and ordinal.
	rows, err := tx.QueryContext(ctx, `SELECT h.instrument_id,h.code,s.statement_type,s.artifact_id,a.sha256,a.content_length,a.local_path,min(s.ingest_run_id)
 FROM fundamental.futu_statement s JOIN core.hk_tracking h USING(instrument_id) JOIN meta.artifact a USING(artifact_id) GROUP BY ALL`)
	if err != nil {
		return err
	}
	type input struct {
		page              futu.Page
		id, artifact, run int64
	}
	var pages []input
	for rows.Next() {
		var p input
		var path string
		if err = rows.Scan(&p.id, &p.page.Code, &p.page.Kind, &p.artifact, &p.page.SHA256, &p.page.Size, &path, &p.run); err != nil {
			rows.Close()
			return err
		}
		if len(p.page.SHA256) != 64 || path != p.page.File() {
			rows.Close()
			return fmt.Errorf("invalid archive path")
		}
		pages = append(pages, p)
	}
	rows.Close()
	if err = rows.Err(); err != nil {
		return err
	}
	for _, p := range pages {
		raw, e := p.page.Read(root)
		if e != nil {
			return e
		}
		payload, e := futu.DecimalPayload(raw, p.page.Kind)
		if e != nil {
			return e
		}
		if _, e = tx.ExecContext(ctx, stageReportsSQL, p.id, p.page.Kind, p.artifact, p.run, payload, "9999-12-31"); e != nil {
			return e
		}
	}
	if _, err = tx.ExecContext(ctx, `DELETE FROM hk_reports r WHERE NOT EXISTS (SELECT 1 FROM fundamental.futu_statement s WHERE r.artifact_id=s.artifact_id AND r.report_index=s.report_index);
 UPDATE hk_reports r SET ingest_run_id=s.ingest_run_id FROM fundamental.futu_statement s WHERE s.artifact_id=r.artifact_id AND s.report_index=r.report_index AND s.ingest_run_id<>r.ingest_run_id;
 INSERT INTO hk_actions FROM market.futu_rehab;`); err != nil {
		return err
	}
	if err = tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT * FROM fundamental.futu_statement EXCEPT SELECT * FROM hk_reports)`).Scan(&bad); err != nil {
		return err
	}
	if bad {
		return fmt.Errorf("schema62 statement differs from its archived page")
	}
	_, err = tx.ExecContext(ctx, futuPublishSQL+`DROP VIEW market.hk_tracking_status; DROP TABLE market.futu_rehab; DROP TABLE fundamental.futu_statement; DROP TABLE core.hk_tracking;`)
	return err
}
