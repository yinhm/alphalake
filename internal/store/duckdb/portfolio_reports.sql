WITH wanted AS (
 SELECT w.instrument_id,w.symbol,
 (SELECT CASE WHEN count(*)=1 THEN min(a.instrument_id) END FROM core.instrument a
  WHERE a.company_id=i.company_id AND a.exchange_mic IN ('XSHE','XSHG') AND a.instrument_type='equity'
    AND (a.list_date IS NULL OR a.list_date<=$1::DATE) AND (a.delist_date IS NULL OR a.delist_date>$1::DATE)) AS mainland_id
 FROM classification.watchlist w JOIN core.instrument i USING(instrument_id)
 WHERE provider='futu' AND list_code IN ('southbound_100','portfolio_hk')
 AND symbol IN (SELECT unnest($2::JSON::VARCHAR[]))
), capital AS (
 SELECT instrument_id,effective_date,total_shares FROM market.share_capital
 WHERE source='futu' AND effective_date<=$1::DATE AND instrument_id IN (FROM wanted SELECT instrument_id)
 QUALIFY row_number() OVER(PARTITION BY instrument_id ORDER BY effective_date DESC)=1
), reports AS (
 SELECT w.instrument_id,substr(w.symbol,4)||'.HK' AS symbol,w.mainland_id,s.report_period,c.fiscal_year,c.fiscal_period,c.statement_type,
 c.accounting_standards,c.currency,c.source_layout,s.net_income_parent_ytd AS income,s.equity_parent AS equity,
 s.total_operating_revenue AS sales,s.operating_profit_cumulative AS op,s.operating_cash_flow_cumulative AS ocf,
 s.fixed_asset_purchase_cash_flow AS fixed_flow,s.intangible_asset_purchase_cash_flow AS intangible_flow,
 s.profit_before_tax AS pretax,s.income_tax_expense AS tax,s.total_equity,s.cash_and_cash_equivalents AS cash,
 list_sum([s.short_term_borrowings,s.current_bank_loans_and_overdrafts,s.other_current_loans,
           s.current_lease_liabilities,s.long_term_bank_loans,s.other_noncurrent_loans,
           s.lease_liabilities,s.convertible_notes_and_bonds,s.issued_debt_instruments]) AS disclosed_debt,
 k.total_shares,k.effective_date,CASE WHEN c.currency='CNY' THEN '1' ELSE f.value END AS fx
 FROM fundamental.report_context c JOIN fundamental.statement_snapshot s USING(source_record_id)
 JOIN wanted w USING(instrument_id)
 JOIN fundamental.source_record r ON r.source_record_id=s.source_record_id AND r.provider_code=w.symbol
 JOIN meta.artifact a ON a.artifact_id=r.artifact_id AND a.source='futu'
 LEFT JOIN capital k ON k.instrument_id=w.instrument_id
 LEFT JOIN market.fx_rates_for_dates($1,$1) f ON f.base_currency=c.currency
 WHERE s.report_period BETWEEN $1::DATE - INTERVAL 5 YEAR AND $1::DATE
 AND (a.fetched_at AT TIME ZONE 'Asia/Shanghai')::DATE<=$1::DATE
)
SELECT to_json(list(reports ORDER BY symbol,report_period DESC,statement_type))::VARCHAR FROM reports
