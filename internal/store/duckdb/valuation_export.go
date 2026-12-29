package duckdb

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"time"
)

var sixDigitCode = regexp.MustCompile(`^[0-9]{6}$`)

// 导出依赖通用期间语义；只读出口不能把尚未迁移的旧库冒充新契约。
func requireStandardFinancialSchema(ctx context.Context, db *sql.DB) error {
	version, err := CurrentSchemaVersion(ctx, db)
	if err != nil {
		return err
	}
	if version != SchemaVersion {
		return fmt.Errorf("standard financial contract requires schema%d; use a current database; older versions require explicit rebuild", SchemaVersion)
	}
	return nil
}

// ExportValuationData 查询同一事务快照，数值以十进制字符串交付，未知证券返回空数据。
func ExportValuationData(ctx context.Context, db *sql.DB, code string, end, asof time.Time) (map[string]any, error) {
	if err := requireStandardFinancialSchema(ctx, db); err != nil {
		return nil, err
	}
	if !sixDigitCode.MatchString(code) || end.IsZero() || asof.IsZero() {
		return nil, errors.New("code, report period and ASOF are required")
	}
	if end.AddDate(0, 0, 1).Day() != 1 || int(end.Month())%3 != 0 {
		return nil, errors.New("report period must be quarter end")
	}
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	// 物化已拒绝重叠映射；只读导出也需保护尚未重新物化的目录变更。
	var overlapping bool
	if err := tx.QueryRowContext(ctx, `SELECT EXISTS (
 SELECT 1 FROM fundamental.provider_field a JOIN fundamental.provider_field b
 ON a.source=b.source AND a.provider_field=b.provider_field AND a.valid_from<b.valid_from
 WHERE a.source='tdx' AND a.canonical_field IS NOT NULL AND b.canonical_field IS NOT NULL
 AND (a.valid_to IS NULL OR b.valid_from<a.valid_to)
 AND (b.valid_to IS NULL OR a.valid_from<b.valid_to))`).Scan(&overlapping); err != nil {
		return nil, fmt.Errorf("validate export mapping intervals: %w", err)
	}
	if overlapping {
		return nil, errors.New("overlapping canonical field mappings; repair catalogue before valuation export")
	}
	output := map[string]any{"contract_version": "alphalake-valuation-v3", "code": code, "report_period": end.Format("2006-01-02"), "information_as_of": asof.UTC().Format(time.RFC3339Nano)}
	// 以窗口分区键限定候选证券，避免逐公司重排全市场事实。不能提前按代码
	// 筛选版本：同一证券的其他代码/来源可能已取代旧事实；代码复用须保留全部身份。
	var first, last sql.NullInt64
	if err := tx.QueryRowContext(ctx, `SELECT min(statement_snapshot.instrument_id),max(statement_snapshot.instrument_id) FROM fundamental.statement_snapshot JOIN fundamental.source_record USING(source_record_id) WHERE provider_code=?`, code).Scan(&first, &last); err != nil {
		return nil, fmt.Errorf("export candidate instruments: %w", err)
	}
	if !first.Valid {
		first.Int64, last.Int64 = 1, 0
	}
	// 只展开本年和上年。TTM、补充项公告匹配与明细必须消费同一批时点事实。
	start := time.Date(end.Year()-1, 1, 1, 0, 0, 0, 0, time.UTC)
	const observations = ` SELECT * FROM fundamental.financial_observations_asof(?,?,?,CAST(? AS TIMESTAMPTZ),min_instrument_id := ?,max_instrument_id := ?)`
	if _, err = tx.ExecContext(ctx, "CREATE TEMP TABLE _valuation_facts AS"+observations, code, start, end, asof, first.Int64, last.Int64); err != nil {
		return nil, fmt.Errorf("select valuation facts: %w", err)
	}
	// 仅有较早历史的身份仍须输出缺期窗口；先用窄表排查，必要时按原规则确认历史可见性。
	var older bool
	if err = tx.QueryRowContext(ctx, `SELECT EXISTS (
 SELECT 1 FROM fundamental.statement_snapshot s JOIN fundamental.source_record r USING(source_record_id)
 JOIN meta.artifact a USING(artifact_id)
 WHERE r.provider_code=? AND s.report_period<? AND s.instrument_id BETWEEN ? AND ?
 AND NOT EXISTS(SELECT 1 FROM _valuation_facts f WHERE f.instrument_id=s.instrument_id AND f.primary_source=a.source))`, code, start, first.Int64, last.Int64).Scan(&older); err != nil {
		return nil, fmt.Errorf("check historical identities: %w", err)
	}
	if older {
		if _, err = tx.ExecContext(ctx, "INSERT INTO _valuation_facts"+observations, code, nil, start.AddDate(0, 0, -1), asof, first.Int64, last.Int64); err != nil {
			return nil, fmt.Errorf("select historical identities: %w", err)
		}
	}
	if _, err = tx.ExecContext(ctx, `CREATE TEMP MACRO _valuation_ttm(end_period) AS TABLE (
 WITH facts AS (SELECT * FROM _valuation_facts WHERE materializer_version!='legacy'),`+ttmSeriesSQL+`)`); err != nil {
		return nil, fmt.Errorf("prepare valuation windows: %w", err)
	}
	queries := []struct {
		name, query string
		args        []any
	}{
		{"source_conflicts", `SELECT CAST(to_json(list(x)) AS VARCHAR) FROM (
    SELECT provider_code AS code,CAST(report_period AS VARCHAR) AS period,artifact_id,artifact_sha256,
    CAST(observed_at AS VARCHAR) AS available_at,reason
    FROM fundamental.provider_conflicts_asof(CAST(? AS TIMESTAMPTZ))
    WHERE source='tdx' AND provider_code=? AND report_period<=CAST(? AS DATE)
      AND report_period>=make_date(year(CAST(? AS DATE))-1,1,1)
    ORDER BY report_period,artifact_id) x`, []any{asof, code, end, end}},
		{"facts", `SELECT CAST(to_json(list(x)) AS VARCHAR) FROM (
    SELECT f.instrument_id,f.provider_code AS code,CAST(f.report_period AS VARCHAR) AS period,f.canonical_field AS field,f.primary_source AS source,f.source_provider_field,
      f.canonical_field,CAST(f.value AS VARCHAR) AS value,f.unit,f.period_type,f.statement_scope,
      f.fact_id,f.revision_key,f.normalization_rule,f.materializer_version,
      CAST(f.announcement_time AS VARCHAR) AS available_at,f.announcement_source,f.revision_key AS artifact_sha256,
      f.value_multiplier AS multiplier,
      sha256(concat_ws('|',f.fact_id,f.instrument_id,f.provider_code,f.report_period,f.canonical_field,f.unit,
        f.period_type,f.statement_scope,f.value_multiplier,f.value::VARCHAR,f.revision_key)) AS fact_sha256,
      d.source_filing_id AS announcement_id,d.sha256 AS pdf_sha256,d.source_url AS pdf_url
    FROM _valuation_facts f
    LEFT JOIN fundamental.filing d ON d.filing_id=f.source_filing_id
    WHERE f.primary_source='tdx' AND f.report_period>=?
    ORDER BY f.report_period,f.canonical_field,f.fact_id) x`, []any{start}},
		{"windows", `SELECT CAST(to_json(list(x)) AS VARCHAR) FROM (
    SELECT instrument_id,provider_code AS code,canonical_field AS field,canonical_field,CAST(value AS VARCHAR) AS value,
      unit,statement_scope,period_type,calculation_basis,coverage_status,required_inputs,available_inputs,
      CAST(latest_input_announcement_time AS VARCHAR) AS available_at,input_periods,input_coefficients,source_fact_ids,source_filing_ids,missing_periods
    FROM _valuation_ttm(CAST(? AS DATE)) ORDER BY canonical_field,instrument_id) x`, []any{end}},
		{"supplements", `SELECT CAST(to_json(list(x)) AS VARCHAR) FROM (
 SELECT * EXCLUDE(review_state) FROM (
    SELECT s.provider_code AS code,CAST(s.report_period AS VARCHAR) AS period,s.item,CAST(s.value AS VARCHAR) AS value,
      s.unit,s.period_basis,s.statement_scope AS scope,f.source_filing_id AS announcement_id,s.pdf_sha256,s.pdf_page,
      f.source_url AS pdf_url,CAST(f.announcement_time AS VARCHAR) AS available_at,s.reviewer,s.review_note,s.import_sha256,s.review_state
    FROM fundamental.reviewed_supplement s JOIN fundamental.filing f ON f.filing_id=s.source_filing_id
    WHERE s.provider_code=? AND s.report_period<=CAST(? AS DATE) AND s.report_period>=make_date(year(CAST(? AS DATE))-1,1,1)
      AND f.announcement_time<=CAST(? AS TIMESTAMPTZ) AND f.sha256=s.pdf_sha256 AND f.resolution_status='resolved'
      AND f.provider_code=s.provider_code AND f.instrument_id IS NOT NULL
      AND (s.statement_scope='finance_subsidiary' OR EXISTS (
        SELECT 1 FROM _valuation_facts current
        WHERE current.source_filing_id=f.filing_id AND current.provider_code=s.provider_code AND current.report_period=s.report_period))
    QUALIFY row_number() OVER(PARTITION BY s.provider_code,s.report_period,s.item ORDER BY f.announcement_time DESC,f.filing_id DESC)=1
     ) selected WHERE review_state='active' ORDER BY period,item) x`, []any{code, end, end, asof}},
	}
	// Mirror metadata is added only for independently reviewed documents, so
	// existing CNINFO-only exported evidence remains byte-compatible.
	mirrors := map[string]json.RawMessage{}
	rows, err := tx.QueryContext(ctx, `SELECT f.source_filing_id,CASE WHEN proof.artifact_id IS NOT NULL THEN v.reviewed_record END
 FROM fundamental.filing f JOIN meta.artifact a ON a.artifact_id=f.artifact_id
 LEFT JOIN fundamental.document_review v ON v.filing_id=f.filing_id
 AND v.document_artifact_id=f.artifact_id AND v.pdf_sha256=f.sha256
 LEFT JOIN meta.artifact proof ON proof.artifact_id=v.review_artifact_id
 AND proof.source='document-review' AND proof.dataset='filing_document_binding'
 AND proof.sha256=sha256(v.reviewed_record) AND proof.source_locator=f.source_url
 WHERE f.source='cninfo' AND f.provider_code=? AND f.report_period<=CAST(? AS DATE)
 AND f.report_period>=make_date(year(CAST(? AS DATE))-1,1,1) AND a.source<>'cninfo'`, code, end, end)
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var id string
		var details sql.NullString
		if err = rows.Scan(&id, &details); err != nil {
			rows.Close()
			return nil, err
		}
		if !details.Valid || !json.Valid([]byte(details.String)) {
			rows.Close()
			return nil, errors.New("mirror document lacks explicit review")
		}
		if _, exists := mirrors[id]; exists {
			rows.Close()
			return nil, errors.New("ambiguous mirror document review")
		}
		mirrors[id] = json.RawMessage(details.String)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return nil, err
	}
	for _, q := range queries {
		var raw sql.NullString
		if err = tx.QueryRowContext(ctx, q.query, q.args...).Scan(&raw); err != nil {
			return nil, fmt.Errorf("export %s: %w", q.name, err)
		}
		if !raw.Valid {
			raw.String = "[]"
		}
		if len(mirrors) > 0 && (q.name == "facts" || q.name == "supplements") {
			var records []map[string]json.RawMessage
			if err = json.Unmarshal([]byte(raw.String), &records); err != nil {
				return nil, err
			}
			for _, r := range records {
				var id string
				if err = json.Unmarshal(r["announcement_id"], &id); err != nil {
					return nil, err
				}
				if review, ok := mirrors[id]; ok {
					r["document_provenance"] = review
				}
			}
			encoded, err := json.Marshal(records)
			if err != nil {
				return nil, err
			}
			raw.String = string(encoded)
		}
		output[q.name] = json.RawMessage(raw.String)
	}
	// 只读事务回滚同时清除本次导出的临时表与宏，连接可直接复用。
	if err = tx.Rollback(); err != nil {
		return nil, err
	}
	return output, nil
}

// ExportSupplementReviewHistory 返回审核原文和前序关系，不把审核时间当公告可用时间。
func ExportSupplementReviewHistory(ctx context.Context, db *sql.DB, code string) (json.RawMessage, error) {
	if !sixDigitCode.MatchString(code) {
		return nil, errors.New("six-digit security code required")
	}
	var raw sql.NullString
	err := db.QueryRowContext(ctx, `SELECT CAST(to_json(list(x)) AS VARCHAR) FROM (
 SELECT h.*,s.import_sha256=h.import_sha256 AS is_current
 FROM fundamental.supplement_review_history h
 LEFT JOIN fundamental.reviewed_supplement s USING(provider_code,report_period,item,source_filing_id)
 WHERE h.provider_code=? ORDER BY h.report_period,h.item,h.recorded_at NULLS FIRST,h.import_sha256) x`, code).Scan(&raw)
	if err != nil {
		return nil, err
	}
	if !raw.Valid {
		return json.RawMessage("[]"), nil
	}
	return json.RawMessage(raw.String), nil
}
