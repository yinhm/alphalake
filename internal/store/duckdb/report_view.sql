CREATE OR REPLACE VIEW fundamental.report AS
-- Rank narrow locators before joining amounts. Never fill holes from an older package.
WITH current_records AS (
    SELECT r.source_record_id FROM fundamental.source_record r JOIN meta.artifact a USING(artifact_id)
    WHERE a.source='tdx' AND r.instrument_id IS NOT NULL
    QUALIFY row_number() OVER (PARTITION BY r.instrument_id,r.report_period
        ORDER BY a.fetched_at DESC,a.artifact_id DESC,r.source_record_id DESC)=1
    UNION ALL
    SELECT source_record_id FROM fundamental.report_context
)
SELECT a.source,r.provider_code,r.artifact_id,r.source_row,r.field_count,i.exchange_mic,i.currency AS quote_currency,
       CASE WHEN a.source='tdx' THEN 'combined' ELSE c.statement_type END AS statement_type,
       CASE WHEN a.source='tdx' THEN year(s.report_period) ELSE c.fiscal_year END AS fiscal_year,
       CASE WHEN a.source='tdx' THEN CASE strftime(s.report_period,'%m%d')
            WHEN '0331' THEN 'Q1' WHEN '0630' THEN 'H1' WHEN '0930' THEN '9M' WHEN '1231' THEN 'FY' END
            ELSE c.fiscal_period END AS fiscal_period,
       CASE WHEN a.source='tdx' THEN 'CNY' ELSE c.currency END AS currency,
       c.accounting_standards,c.source_layout,c.auditor_report,c.source_period,s.*
FROM current_records JOIN fundamental.statement_snapshot s USING(source_record_id)
JOIN fundamental.source_record r USING(source_record_id)
JOIN meta.artifact a USING(artifact_id) JOIN core.instrument i ON i.instrument_id=s.instrument_id
LEFT JOIN fundamental.report_context c ON c.source_record_id=s.source_record_id;
