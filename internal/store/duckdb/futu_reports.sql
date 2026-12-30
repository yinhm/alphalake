INSERT INTO fundamental.provider_field(source,provider_field,canonical_field,display_name,unit,value_kind,period_basis,zero_policy,notes)
SELECT 'futu',p.code,p.field,p.label,f.unit,f.value_kind,f.period_basis,'allow','parent shareholders'
FROM (VALUES ('NORMAL_HK/income/51','net_income_parent_ytd','Net Income to Parent Company'),
             ('NORMAL_HK/balance/110','equity_parent','Stockholders'' Equity')) p(code,field,label)
JOIN fundamental.field f ON f.canonical_field=p.field AND f.value_kind='monetary'
ON CONFLICT DO NOTHING;

-- Revisions replace a fiscal statement, never a different period ending the same day.
CREATE TEMP TABLE _reports AS
SELECT r.* EXCLUDE(items),len(items) AS field_count,r.artifact_id*65536+report_index AS id,
       d.identifier_value AS symbol,CASE period_type WHEN 1 THEN 'Q1' WHEN 5 THEN 'H1' WHEN 6 THEN '9M' WHEN 7 THEN 'FY' END AS fiscal_period
FROM hk_reports r JOIN meta.artifact a ON a.artifact_id=r.artifact_id AND a.source='futu' AND a.dataset=r.statement_type
JOIN core.instrument_identifier d ON r.instrument_id=d.instrument_id AND d.provider='futu' AND d.identifier_type='symbol'
    AND d.valid_to IS NULL AND d.is_primary AND starts_with(a.source_locator,d.identifier_value||'/');
CREATE UNIQUE INDEX _period ON _reports(instrument_id,statement_type,fiscal_year,fiscal_period);
SELECT CASE WHEN count(*)<>(SELECT count(*) FROM hk_reports) THEN error('invalid financial source identity') END FROM _reports;

CREATE TEMP TABLE _replace AS
SELECT s.source_record_id
FROM fundamental.statement_snapshot s JOIN fundamental.report_context c USING(source_record_id)
JOIN fundamental.source_record l USING(source_record_id) JOIN meta.artifact a USING(artifact_id)
JOIN _reports r ON r.instrument_id=s.instrument_id AND r.statement_type=c.statement_type
    AND r.fiscal_year=c.fiscal_year AND r.fiscal_period=c.fiscal_period
WHERE a.source='futu' AND r.id<>s.source_record_id;
DELETE FROM fundamental.statement_snapshot WHERE source_record_id IN (FROM _replace);
DELETE FROM fundamental.report_context WHERE source_record_id IN (FROM _replace);
DROP TABLE _replace;
DELETE FROM _reports WHERE id IN (SELECT source_record_id FROM fundamental.report_context);
INSERT INTO fundamental.source_record BY NAME
SELECT id AS source_record_id,artifact_id,report_index AS source_row,symbol AS provider_code,field_count,report_period,instrument_id
FROM _reports WHERE id NOT IN (SELECT source_record_id FROM fundamental.source_record);
SELECT CASE WHEN EXISTS (
    SELECT 1 FROM _reports r JOIN fundamental.source_record l ON l.source_record_id=r.id
    WHERE row(l.artifact_id,l.source_row,l.instrument_id,l.provider_code,l.report_period,l.field_count)
       IS DISTINCT FROM row(r.artifact_id,r.report_index,r.instrument_id,r.symbol,r.report_period,r.field_count)
) THEN error('source locator conflict') END;
INSERT INTO fundamental.report_context
SELECT id,statement_type,fiscal_year,fiscal_period,currency,accounting_standards,structure_name,auditor_report,period_text FROM _reports;

-- A renamed, duplicated or rounded mapped item must not silently change a standard value.
CREATE TEMP TABLE _amounts AS
WITH items AS (
    SELECT r.id,h.statement_type,h.structure_name,h.report_period,unnest(h.items) AS item
    FROM hk_reports h JOIN _reports r USING(artifact_id,report_index)
)
SELECT id,m.canonical_field,
    CASE WHEN item.display_name IS DISTINCT FROM m.display_name OR item.value_type IS DISTINCT FROM 'amount'
        OR m.unit IS DISTINCT FROM 'report_currency' OR m.value_multiplier IS DISTINCT FROM 1 OR m.zero_policy<>'allow'
        OR m.value_kind IS DISTINCT FROM 'monetary'
        OR m.period_basis IS DISTINCT FROM CASE WHEN statement_type='balance' THEN 'instant' ELSE 'ytd' END
        OR item.data<>round(item.data,10) THEN error('invalid mapped amount '||m.provider_field)
        ELSE item.data::DECIMAL(38,10) END AS amount
FROM items JOIN fundamental.provider_field m
    ON m.source='futu' AND m.provider_field=structure_name||'/'||statement_type||'/'||item.field_id
    AND m.valid_from<=report_period AND (m.valid_to IS NULL OR m.valid_to>report_period);
CREATE UNIQUE INDEX _amount ON _amounts(id,canonical_field);
INSERT INTO fundamental.statement_snapshot BY NAME
SELECT r.id AS source_record_id,r.instrument_id,r.report_period,r.ingest_run_id,'unavailable' AS announcement_source,v.* EXCLUDE(id)
FROM _reports r LEFT JOIN (
    PIVOT _amounts ON canonical_field IN (
        total_operating_revenue,revenue_cumulative,cost_of_revenue,operating_profit_cumulative,net_income_ytd,net_income_parent_ytd,equity_parent,
        total_assets,current_assets,noncurrent_assets,total_liabilities,current_liabilities,noncurrent_liabilities,
        total_equity,operating_cash_flow_cumulative,investing_cash_flow_cumulative,financing_cash_flow_cumulative
    ) USING first(amount)
) v USING(id);
DROP TABLE _amounts;
DROP TABLE _reports;
