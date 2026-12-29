WITH asof_day AS (SELECT $1::DATE AS pricing_day),
securities AS (
 SELECT instrument_id,symbol,provider AS price_source,list_code
 FROM classification.watchlist
 WHERE (list_code,provider) IN (('coverage_500','tdx'),('southbound_100','futu'))
 UNION ALL
 SELECT instrument_id,identifier_value,'tencent','benchmark'
 FROM core.instrument_identifier
 WHERE (provider,identifier_value) IN (('tdx','sh000300'),('tencent','hkHSI'))
 AND identifier_type='symbol' AND valid_to IS NULL AND is_primary
), sessions AS (
 SELECT exchange_mic, max(is_open) FILTER (trade_date=pricing_day) AS market_open,
 max(trade_date) FILTER (is_open) AS expected_date
 FROM market.trading_calendar,asof_day
 WHERE source='hkex' AND trade_date<=pricing_day GROUP BY exchange_mic
), recent AS (
 SELECT instrument_id,source AS price_source,max(trade_date) AS price_date,
 arg_max_null(close,trade_date) AS last_close,arg_max_null(volume,trade_date) AS volume
 FROM market.ohlcv_daily,asof_day
 WHERE history_synced AND trade_date<=pricing_day AND instrument_id IN (SELECT instrument_id FROM securities)
 GROUP BY instrument_id,source
), prices AS (
 SELECT s.list_code,s.symbol,i.name,i.instrument_id,i.company_id,i.exchange_mic,i.currency,
 s.price_source,m.market_open,m.expected_date,
 CASE WHEN i.exchange_mic='XHKG' THEN sb.is_open END AS southbound_open,
 max(p.price_date) OVER (PARTITION BY s.list_code,i.exchange_mic,s.price_source) AS latest_peer_date,
 p.price_date,pricing_day-p.price_date AS price_age_days,p.last_close,
 CASE WHEN m.market_open IS NULL THEN 'calendar_missing'
      WHEN i.list_date>pricing_day THEN 'before_listing'
      WHEN i.delist_date<=pricing_day THEN 'delisted'
      WHEN p.price_date IS NULL THEN 'no_history'
      WHEN m.expected_date IS NULL THEN 'calendar_missing'
      WHEN p.price_date>m.expected_date THEN 'calendar_conflict'
      WHEN p.price_date<m.expected_date THEN 'open_day_missing'
      WHEN p.last_close IS NULL OR p.last_close<=0 THEN 'invalid_close'
      WHEN p.volume=0 THEN 'zero_volume'
      WHEN m.market_open THEN 'same_day' ELSE 'closed_carried' END AS price_status,
 CASE i.currency WHEN 'CNY' THEN 'identity' WHEN 'HKD' THEN f.status ELSE 'unsupported' END AS fx_status,
 CASE i.currency WHEN 'CNY' THEN pricing_day WHEN 'HKD' THEN f.fixing_date END AS fx_date,
 CASE i.currency WHEN 'CNY' THEN 0 WHEN 'HKD' THEN f.age_days END AS fx_age_days,
 CASE i.currency WHEN 'CNY' THEN 1 WHEN 'HKD' THEN f.value::DECIMAL(18,12) END AS fx_cny
 FROM securities s JOIN core.instrument i USING(instrument_id)
 CROSS JOIN asof_day
 LEFT JOIN sessions m USING(exchange_mic)
 LEFT JOIN recent p USING(instrument_id,price_source)
 LEFT JOIN market.trading_calendar sb ON sb.trade_date=pricing_day AND sb.exchange_mic='XHKG' AND sb.source='hkex_southbound'
 LEFT JOIN market.fx_rates_for_dates($1,$1) f ON f.base_currency='HKD'
), valued AS (
 SELECT *,CASE WHEN price_status IN ('same_day','closed_carried') THEN last_close END AS close
 FROM prices
), results AS (
 SELECT *,CASE WHEN list_code<>'benchmark' THEN close*fx_cny END AS close_cny FROM valued
)
SELECT to_json({day:$1,prices:list(results ORDER BY list_code,symbol)})::VARCHAR FROM results
