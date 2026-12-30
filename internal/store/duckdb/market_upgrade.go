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

//go:embed futu_reports.sql
var futuReportsSQL string

//go:embed futu_publish.sql
var futuActionsSQL string

var futuPublishSQL = futuReportsSQL + futuActionsSQL

// UpgradeMarketModel only runs on an unpublished, checkpointed copy.
func UpgradeMarketModel(ctx context.Context, db *sql.DB) error {
	v, err := CurrentSchemaVersion(ctx, db)
	if err != nil {
		return err
	}
	if v < 61 || v >= SchemaVersion {
		return fmt.Errorf("market upgrade requires schema61 through 68, got %d", v)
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
	if _, err = tx.ExecContext(ctx, capitalFieldsSQL); err != nil {
		return err
	}
	fields, err := loadSnapshotFields(ctx, tx)
	if err != nil {
		return err
	}
	for _, f := range fields {
		switch f.Name {
		case "current_bank_loans_and_overdrafts", "other_current_loans", "current_lease_liabilities", "long_term_bank_loans", "other_noncurrent_loans", "convertible_notes_and_bonds", "issued_debt_instruments", "fixed_asset_purchase_cash_flow", "intangible_asset_purchase_cash_flow":
			if _, err = tx.ExecContext(ctx, `ALTER TABLE fundamental.statement_snapshot ADD COLUMN IF NOT EXISTS `+f.Name+` DECIMAL(38,10)`); err != nil {
				return err
			}
		}
	}
	// DuckDB cannot ALTER the table after a migration has already updated its rows.
	if v < 64 {
		if err = upgradeActionTerms(ctx, tx, v, root); err != nil {
			return err
		}
	} else if v == 67 {
		if _, err = tx.ExecContext(ctx, dividendComponentsSQL); err != nil {
			return err
		}
		if err = rematchDividendArchives(ctx, tx); err != nil {
			return fmt.Errorf("replay dividend archives: %w", err)
		}
	} else if v < 67 {
		if _, err = tx.ExecContext(ctx, distributionSQL); err != nil {
			return fmt.Errorf("upgrade distribution columns: %w", err)
		}
	}
	if v < 65 {
		// A conflicting provider must fail the whole migration, never win by row order.
		if _, err = tx.ExecContext(ctx, `
  ALTER TABLE market.ohlcv_daily RENAME TO _previous_daily;
  ALTER TABLE market.ohlcv_archive RENAME TO _previous_archive;`+dailyPricesSQL+`
  INSERT INTO market.ohlcv_daily SELECT * FROM market._previous_daily ORDER BY instrument_id,trade_date;
  INSERT INTO market.ohlcv_archive SELECT * FROM market._previous_archive;
  DROP TABLE market._previous_daily;
  DROP TABLE market._previous_archive;
  INSERT INTO meta.schema_version(version,description) VALUES(65,'One ordered daily price per instrument and trade date')`); err != nil {
			return fmt.Errorf("rebuild daily storage: %w", err)
		}
	}
	if v >= 63 {
		if _, err = tx.ExecContext(ctx, reportViewSQL); err != nil {
			return err
		}
	}
	queries, err := snapshotObservationQueries(fields)
	if err != nil {
		return err
	}
	if _, err = tx.ExecContext(ctx, queries+financialQueriesSQL); err != nil {
		return err
	}
	if v < 66 {
		if _, err = tx.ExecContext(ctx, `INSERT INTO meta.schema_version(version,description) VALUES(66,'Resolved statement diagnostics and report-scoped field lineage')`); err != nil {
			return err
		}
	}
	if v < 67 {
		if _, err = tx.ExecContext(ctx, fxCalendarSQL+`INSERT INTO meta.schema_version(version,description) VALUES(67,'Dividend evidence and reference FX calendar')`); err != nil {
			return fmt.Errorf("upgrade distribution and FX terms: %w", err)
		}
	}
	if v < 68 {
		if _, err = tx.ExecContext(ctx, `INSERT INTO meta.schema_version(version,description) VALUES(68,'Declared cash dividend components')`); err != nil {
			return err
		}
	}
	if v >= 63 {
		if err = rebuildReportCapital(ctx, tx, root); err != nil {
			return err
		}
	}
	if _, err = tx.ExecContext(ctx, `INSERT INTO meta.schema_version(version,description) VALUES(69,'Cross-market borrowing and investment cash flow components')`); err != nil {
		return err
	}
	return tx.Commit()
}

func upgradeActionTerms(ctx context.Context, tx *sql.Tx, v int, root string) error {
	var err error
	if v < 63 {
		if _, err = tx.ExecContext(ctx, fieldUnitsSQL+crossMarketSQL); err != nil {
			return err
		}
		if v == 62 {
			if err = migrateTracking(ctx, tx, root); err != nil {
				return err
			}
		}
	}
	if _, err = tx.ExecContext(ctx, actionTermsSQL+distributionSQL); err != nil {
		return err
	}
	if err = applyFutuActionTerms(ctx, tx, root); err != nil {
		return err
	}
	if _, err = tx.ExecContext(ctx, trackingStatusSQL+`INSERT INTO meta.schema_version(version,description) VALUES(64,'Shared corporate action terms and distribution currency')`); err != nil {
		return err
	}
	return nil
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
	if err = stageFutuArchives(ctx, tx, root, `SELECT h.instrument_id,h.code,s.statement_type,s.artifact_id,a.sha256,a.content_length,a.local_path,min(s.ingest_run_id)
 FROM fundamental.futu_statement s JOIN core.hk_tracking h USING(instrument_id) JOIN meta.artifact a USING(artifact_id) GROUP BY ALL`, stageReportsSQL); err != nil {
		return err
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

const distributionSQL = `ALTER TABLE market.corporate_action ADD COLUMN announcement_date DATE;
ALTER TABLE market.corporate_action ADD COLUMN reported_record_date DATE;
ALTER TABLE market.corporate_action ADD COLUMN record_date DATE;
ALTER TABLE market.corporate_action ADD COLUMN transfer_deadline TIMESTAMPTZ;
ALTER TABLE market.corporate_action ADD COLUMN payable_date DATE;
ALTER TABLE market.corporate_action ADD COLUMN dividend_status VARCHAR;
ALTER TABLE market.corporate_action ADD COLUMN dividend_fiscal_year VARCHAR;
ALTER TABLE market.corporate_action ADD COLUMN dividend_match VARCHAR;
ALTER TABLE market.corporate_action ADD COLUMN dividend_artifact_id BIGINT;
ALTER TABLE market.corporate_action ADD COLUMN dividend_index INTEGER;
ALTER TABLE market.corporate_action ADD COLUMN record_evidence_id BIGINT;
` + dividendComponentsSQL

const dividendComponentsSQL = `ALTER TABLE market.corporate_action ADD COLUMN dividend_components STRUCT(
 artifact_id BIGINT, source_index INTEGER, fiscal_year VARCHAR, announcement_date DATE, currency VARCHAR,
 ordinary_per_10 DECIMAL(30,11), special_per_10 DECIMAL(30,11), reported_total_per_10 DECIMAL(30,11))[];
`

const actionTermsSQL = `ALTER TABLE market.corporate_action ADD COLUMN special_dividend_per_10 DECIMAL(30,10);
ALTER TABLE market.corporate_action ADD COLUMN distribution_currency VARCHAR;`

func stageFutuArchives(ctx context.Context, tx snapshotDB, root, query, stage string) error {
	rows, err := tx.QueryContext(ctx, query)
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
		args := []any{p.id, p.page.Kind, p.artifact, p.run, payload, "9999-12-31"}
		if p.page.Kind == "rehab" {
			args = []any{p.id, p.artifact, payload, p.artifact}
		}
		if _, e = tx.ExecContext(ctx, stage, args...); e != nil {
			return e
		}
	}

	return nil
}

// Live replacement and upgrades resolve the same hash-checked source rows.
func applyFutuActionTerms(ctx context.Context, tx snapshotDB, root string) error {
	if _, err := tx.ExecContext(ctx, `CREATE TEMP TABLE _terms(
        instrument_id BIGINT,artifact_id BIGINT,day DATE,kinds VARCHAR[],details VARCHAR,
        ordinary DECIMAL(30,12),special DECIMAL(30,12),price DECIMAL(30,12),
        bonus DOUBLE,rights DOUBLE,scale DOUBLE,PRIMARY KEY(instrument_id,artifact_id,day));
        CREATE TEMP MACRO _shares(active,base,entitlement) AS CASE
            WHEN active AND base>0 AND entitlement>0 THEN entitlement/base
            WHEN active OR coalesce(base,0)<>0 OR coalesce(entitlement,0)<>0 THEN error('invalid share entitlement') END;`); err != nil {
		return err
	}
	err := stageFutuArchives(ctx, tx, root, `
        SELECT c.instrument_id,substr(d.identifier_value,4),a.dataset,c.artifact_id,a.sha256,a.content_length,a.local_path,min(c.ingest_run_id)
        FROM market.corporate_action c JOIN meta.artifact a USING(artifact_id)
        JOIN core.instrument_identifier d ON d.instrument_id=c.instrument_id AND d.provider='futu' AND d.identifier_type='symbol'
            AND d.is_primary AND d.valid_to IS NULL AND starts_with(a.source_locator,d.identifier_value||'/rehab/')
        WHERE c.source='futu' AND a.source='futu' AND a.dataset='rehab' GROUP BY ALL`, `
        INSERT INTO _terms
        SELECT ?,?,ex_div_date,action_types,desc_sc,per_cash_div,special_dividend,allotment_price,
            nullif(coalesce(_shares('BONUS_STK' IN action_types,bonus_base,bonus_ert),0)
                   +coalesce(_shares('INTOSHARES' IN action_types,transfer_base,transfer_ert),0),0)*10,
            _shares('ALLOT' IN action_types,allot_base,allot_ert)*10,
            coalesce(_shares('SPLIT' IN action_types,split_base,split_ert),_shares('JOIN' IN action_types,join_base,join_ert))
        FROM (SELECT unnest(from_json_strict(?, '[{"ex_div_date":"DATE","action_types":["VARCHAR"],"desc_sc":"VARCHAR",
            "per_cash_div":"DECIMAL(30,12)","special_dividend":"DECIMAL(30,12)","allotment_price":"DECIMAL(30,12)",
            "bonus_base":"BIGINT","bonus_ert":"BIGINT","transfer_base":"BIGINT","transfer_ert":"BIGINT",
            "allot_base":"BIGINT","allot_ert":"BIGINT","split_base":"BIGINT","split_ert":"BIGINT","join_base":"BIGINT","join_ert":"BIGINT"}]'),recursive:=true))
        WHERE ex_div_date IN (SELECT action_date FROM market.corporate_action WHERE source='futu' AND artifact_id=?)`)
	if err != nil {
		return err
	}
	_, err = tx.ExecContext(ctx, `
        SELECT CASE WHEN EXISTS(
          SELECT 1 FROM market.corporate_action c LEFT JOIN _terms t
            ON c.instrument_id=t.instrument_id AND c.artifact_id=t.artifact_id AND c.action_date=t.day
          WHERE c.source='futu' AND (t.day IS NULL
              OR row(c.source_action_types,c.description,c.cash_dividend_per_10) IS DISTINCT FROM row(t.kinds,t.details,t.ordinary*10)
              OR ('DIVIDEND' IN kinds)<>(coalesce(ordinary,0)>0) OR ordinary<0
              OR ('SPECIALDIVIDEND' IN kinds)<>(coalesce(special,0)>0) OR special<0 OR special*10<>round(special*10,10)
              OR ('ALLOT' IN kinds)<>(coalesce(price,0)>0) OR price<0 OR price<>round(price,10)
              OR ('SPLIT' IN kinds AND 'JOIN' IN kinds))
        ) THEN error('invalid or unmatched corporate action terms') END;
        UPDATE market.corporate_action c SET
            special_dividend_per_10=CASE WHEN 'SPECIALDIVIDEND' IN kinds THEN special*10 END,
            distribution_currency=CASE WHEN kinds && ['DIVIDEND','SPECIALDIVIDEND','ALLOT']
                AND list_distinct(regexp_extract_all(details,'[A-Z]{3}'))=['HKD'] THEN 'HKD' END,
            rights_price=CASE WHEN 'ALLOT' IN kinds THEN price END,rights_per_10=rights,
            bonus_or_split_per_10=bonus,scale_factor=scale
        FROM _terms t WHERE c.source='futu' AND c.instrument_id=t.instrument_id AND c.artifact_id=t.artifact_id AND c.action_date=t.day;
        DROP TABLE _terms; DROP MACRO _shares;`)
	return err
}

func rebuildReportCapital(ctx context.Context, tx *sql.Tx, root string) error {
	if _, err := tx.ExecContext(ctx, futuStageSQL); err != nil {
		return err
	}
	if e := stageFutuArchives(ctx, tx, root, `SELECT s.instrument_id,substr(l.provider_code,4),r.statement_type,l.artifact_id,a.sha256,a.content_length,a.local_path,min(s.ingest_run_id)
FROM fundamental.report_context r JOIN fundamental.statement_snapshot s USING(source_record_id)
JOIN fundamental.source_record l USING(source_record_id) JOIN meta.artifact a USING(artifact_id)
WHERE a.source='futu' GROUP BY ALL`, stageReportsSQL); e != nil {
		return e
	}
	if _, e := tx.ExecContext(ctx, `DELETE FROM hk_reports h WHERE NOT EXISTS(SELECT 1 FROM fundamental.report_context r WHERE r.source_record_id=h.artifact_id*65536+h.report_index);
DELETE FROM fundamental.statement_snapshot WHERE source_record_id IN (SELECT artifact_id*65536+report_index FROM hk_reports);
DELETE FROM fundamental.report_context WHERE source_record_id IN (SELECT artifact_id*65536+report_index FROM hk_reports);`); e != nil {
		return e
	}

	_, err := tx.ExecContext(ctx, futuReportsSQL)
	return err
}
