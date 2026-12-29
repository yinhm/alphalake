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
        total_operating_revenue,revenue_cumulative,cost_of_revenue,operating_profit_cumulative,net_income_ytd,
        total_assets,current_assets,noncurrent_assets,total_liabilities,current_liabilities,noncurrent_liabilities,
        total_equity,operating_cash_flow_cumulative,investing_cash_flow_cumulative,financing_cash_flow_cumulative
    ) USING first(amount)
) v USING(id);
DROP TABLE _amounts;
DROP TABLE _reports;

-- The feed supplies a full event history. Do not splice new cumulative factors into an old chain.
SELECT CASE WHEN EXISTS(
    SELECT 1 FROM market.corporate_action a WHERE a.source='futu'
      AND a.instrument_id IN (SELECT instrument_id FROM hk_reports)
      AND NOT EXISTS (SELECT 1 FROM hk_actions b WHERE b.instrument_id=a.instrument_id)
) THEN error('empty replacement event history') END;
DELETE FROM market.adjustment_segment WHERE source='futu' AND method='provider_cumulative'
    AND instrument_id IN (SELECT instrument_id FROM hk_actions);
DELETE FROM market.corporate_action WHERE source='futu' AND instrument_id IN (SELECT instrument_id FROM hk_actions);
INSERT INTO market.corporate_action BY NAME
SELECT instrument_id,ex_div_date AS action_date,
    CASE WHEN action_types && ['SPLIT','JOIN'] THEN 'scale'
         WHEN action_types && ['SPINOFF'] THEN 'spinoff'
         WHEN action_types && ['DIVIDEND','SPECIALDIVIDEND','INTOSHARES','BONUS_STK','ALLOT'] THEN 'distribution'
         ELSE 'other' END AS action_type,
    action_types AS source_action_types,description,per_cash_div*10 AS cash_dividend_per_10,
    'futu' AS source,artifact_id||'/'||ex_div_date AS source_record_id,artifact_id,ingest_run_id
FROM hk_actions;
-- 先匹配实际交易日，再剔除首尾价格锚点之外的累计影响。原系数保留在事件归档。
INSERT INTO market.adjustment_segment(instrument_id,effective_from,effective_to,qfq_mul,qfq_add,hfq_mul,hfq_add,method,source,ingest_run_id)
WITH intervals AS (
    SELECT instrument_id,lag(ex_div_date) OVER w AS start_day,ex_div_date AS stop_day,
        forward_a AS qa,forward_b AS qb,lag(backward_a,1,1) OVER w AS ha,lag(backward_b,1,0) OVER w AS hb,ingest_run_id
    FROM hk_actions WINDOW w AS (PARTITION BY instrument_id ORDER BY ex_div_date)
    UNION ALL
    SELECT instrument_id,ex_div_date,NULL,1,0,backward_a,backward_b,ingest_run_id FROM hk_actions
    QUALIFY row_number() OVER (PARTITION BY instrument_id ORDER BY ex_div_date DESC)=1
), trading AS (
    SELECT instrument_id,min(d.trade_date) AS first_day,max(d.trade_date) AS last_day,
           i.qa,i.qb,i.ha,i.hb,i.ingest_run_id
    FROM intervals i JOIN market.ohlcv_daily d USING(instrument_id)
    WHERE d.source='futu' AND d.history_synced
      AND (i.start_day IS NULL OR d.trade_date>=i.start_day)
      AND (i.stop_day IS NULL OR d.trade_date<i.stop_day)
    GROUP BY instrument_id,i.start_day,i.qa,i.qb,i.ha,i.hb,i.ingest_run_id
)
SELECT instrument_id,first_day,CASE WHEN last_day<>max(last_day) OVER w THEN last_day END,
    qa/last_value(qa) OVER w,(qb-last_value(qb) OVER w)/last_value(qa) OVER w,
    ha/first_value(ha) OVER w,(hb-first_value(hb) OVER w)/first_value(ha) OVER w,
    'provider_cumulative','futu',ingest_run_id
FROM trading WINDOW w AS (PARTITION BY instrument_id ORDER BY first_day ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING);
DROP TABLE hk_actions;
DROP TABLE hk_reports;
