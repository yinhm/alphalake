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
