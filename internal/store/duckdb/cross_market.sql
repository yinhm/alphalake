UPDATE fundamental.field SET unit=replace(unit,'CNY','report_currency') WHERE unit IN ('CNY','CNY/share');
-- Source identifiers are optional. A feed without a market byte has no such value.
ALTER TABLE fundamental.source_record ALTER COLUMN market_marker DROP NOT NULL;
ALTER TABLE market.corporate_action ADD COLUMN source_action_types VARCHAR[];
ALTER TABLE market.corporate_action ADD COLUMN description VARCHAR;

CREATE VIEW classification.watchlist AS
SELECT t.taxonomy_code AS list_code,n.source_node_code AS group_code,n.name AS group_name,
       i.instrument_id,i.name,i.instrument_type,i.exchange_mic,i.currency AS quote_currency,
       d.provider,d.identifier_value AS symbol,m.effective_from,m.effective_to,m.artifact_id
FROM classification.taxonomy t JOIN classification.node n USING(taxonomy_id)
JOIN classification.membership m ON m.node_id=n.node_id AND m.source=t.source
JOIN core.instrument i ON i.instrument_id=m.instrument_id
JOIN core.instrument_identifier d ON d.instrument_id=i.instrument_id AND d.is_primary
    AND d.identifier_type='symbol' AND d.valid_to IS NULL
WHERE t.taxonomy_type='watchlist' AND m.effective_to IS NULL;

-- Only non-derivable context is stored. The archived page + row locates every original item.
CREATE TABLE fundamental.report_context(
    source_record_id BIGINT PRIMARY KEY,
    statement_type VARCHAR NOT NULL CHECK(statement_type IN ('income','balance','cashflow','combined')),
    fiscal_year INTEGER NOT NULL, fiscal_period VARCHAR NOT NULL CHECK(fiscal_period IN ('Q1','H1','9M','FY')),
    currency VARCHAR NOT NULL CHECK(regexp_full_match(currency,'[A-Z]{3}')),
    accounting_standards VARCHAR, source_layout VARCHAR, auditor_report VARCHAR, source_period VARCHAR NOT NULL
);

CREATE VIEW fundamental.report AS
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

CREATE VIEW market.tracking_status AS
WITH d AS (SELECT instrument_id,source AS provider,count(*) AS daily_rows,max(trade_date) AS last_trade_date
    FROM market.ohlcv_daily GROUP BY ALL),
f AS (SELECT instrument_id,source AS provider,count(*) AS statements,
    max(report_period) FILTER(statement_type IN ('combined','income')) AS income_through,
    max(report_period) FILTER(statement_type IN ('combined','balance')) AS balance_through,
    max(report_period) FILTER(statement_type IN ('combined','cashflow')) AS cashflow_through
    FROM fundamental.report GROUP BY ALL),
a AS (SELECT instrument_id,source AS provider,count(*) AS actions FROM market.corporate_action GROUP BY ALL)
SELECT w.*,coalesce(d.daily_rows,0) AS daily_rows,d.last_trade_date,coalesce(f.statements,0) AS statements,
    f.income_through,f.balance_through,f.cashflow_through,coalesce(a.actions,0) AS actions
FROM classification.watchlist w LEFT JOIN d USING(instrument_id,provider)
LEFT JOIN f USING(instrument_id,provider) LEFT JOIN a USING(instrument_id,provider);

-- A field number is local to its statement and layout. Never infer sign or currency from a ticker.
INSERT INTO fundamental.provider_field(source,provider_field,canonical_field,display_name,unit,value_kind,period_basis,zero_policy,notes)
SELECT 'futu',p.code,p.field,p.label,f.unit,f.value_kind,f.period_basis,'allow','cumulative reports v1'
FROM (VALUES
 ('NORMAL_HK/income/1','total_operating_revenue','Total Revenue'),
 ('NORMAL_HK/income/2','revenue_cumulative','Operating Revenue'),
 ('NORMAL_HK/income/5','cost_of_revenue','Cost of Revenue'),
 ('NORMAL_HK/income/34','operating_profit_cumulative','Operating Profit'),
 ('NORMAL_HK/income/45','net_income_ytd','Net Profit'),
 ('BANK_HK/income/52','net_income_ytd','Net Profit'),
 ('INSURANCE_HK/income/40','net_income_ytd','Net Profit'),
 ('NORMAL_HK/balance/1','total_assets','Total Assets'),
 ('NORMAL_HK/balance/2','current_assets','Total Current Assets'),
 ('NORMAL_HK/balance/29','noncurrent_assets','Total Non-Current Assets'),
 ('NORMAL_HK/balance/60','total_liabilities','Total Liabilities'),
 ('NORMAL_HK/balance/61','current_liabilities','Total Current Liabilities'),
 ('NORMAL_HK/balance/88','noncurrent_liabilities','Total Non-Current Liabilities'),
 ('NORMAL_HK/balance/109','total_equity','Total Equity'),
 ('BANK_HK/balance/1','total_assets','Total Assets'),
 ('BANK_HK/balance/33','total_liabilities','Total Liabilities'),
 ('BANK_HK/balance/53','total_equity','Total Equity'),
 ('INSURANCE_HK/balance/1','total_assets','Total Assets'),
 ('INSURANCE_HK/balance/29','total_liabilities','Total Liabilities'),
 ('INSURANCE_HK/balance/49','total_equity','Total Equity'),
 ('NORMAL_HK/cashflow/1','operating_cash_flow_cumulative','Operating Cash Flow'),
 ('NORMAL_HK/cashflow/69','investing_cash_flow_cumulative','Net cash flow from investing'),
 ('NORMAL_HK/cashflow/86','financing_cash_flow_cumulative','Financing Cash Flow')
) p(code,field,label) JOIN fundamental.field f ON f.canonical_field=p.field AND f.value_kind='monetary';
