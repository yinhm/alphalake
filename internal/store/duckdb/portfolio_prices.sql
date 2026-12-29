WITH asof_day AS (SELECT $1::DATE AS pricing_day),
requested AS (
 SELECT unnest($2::JSON::VARCHAR[]) AS symbol
), securities AS (
 SELECT instrument_id,symbol,provider AS price_source,list_code
 FROM classification.watchlist
 WHERE $2 IS NULL AND (list_code,provider) IN (('coverage_500','tdx'),('southbound_100','futu'))
 UNION ALL
 SELECT DISTINCT d.instrument_id,r.symbol,d.provider,coalesce(w.list_code,'outside')
 FROM requested r JOIN core.instrument_identifier d ON d.identifier_value=r.symbol
 JOIN core.instrument i ON i.instrument_id=d.instrument_id
 LEFT JOIN classification.watchlist w ON w.instrument_id=d.instrument_id AND w.provider=d.provider AND w.symbol=r.symbol
 CROSS JOIN asof_day
 WHERE d.identifier_type='symbol' AND d.is_primary AND i.instrument_type='equity'
 AND (d.valid_from IS NULL OR d.valid_from<=pricing_day) AND (d.valid_to IS NULL OR d.valid_to>pricing_day)
 AND ((d.provider='futu' AND i.exchange_mic='XHKG' AND i.currency='HKD' AND regexp_full_match(r.symbol,'HK[.][0-9]{5}'))
   OR (d.provider='tdx' AND i.currency='CNY' AND ((i.exchange_mic='XSHG' AND regexp_full_match(r.symbol,'sh[0-9]{6}'))
   OR (i.exchange_mic='XSHE' AND regexp_full_match(r.symbol,'sz[0-9]{6}')))))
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
 arg_max_null(version_id,trade_date) AS price_version,arg_max_null(close,trade_date) AS last_close,arg_max_null(volume,trade_date) AS volume
 FROM market.ohlcv_daily,asof_day
 WHERE history_synced AND trade_date<=pricing_day AND instrument_id IN (SELECT instrument_id FROM securities)
 GROUP BY instrument_id,source
), hkd AS (
 SELECT fixing_date,age_days,status,value,release_id FROM market.fx_rates_for_dates($1,$1) WHERE base_currency='HKD'
), actions AS (
 SELECT s.symbol,a.action_date,a.action_type,a.source,a.source_action_types,a.cash_dividend_per_10,
 a.special_dividend_per_10,a.distribution_currency,a.bonus_or_split_per_10,a.rights_per_10,
 a.scale_factor,a.description,a.payable_date,a.ingest_run_id,a.source_record_id
 FROM market.corporate_action a JOIN securities s ON s.instrument_id=a.instrument_id AND a.source=s.price_source
 WHERE a.action_date>$3::DATE AND a.action_date<=$1::DATE
), prices AS (
 SELECT s.list_code,s.symbol,i.name,i.instrument_id,i.company_id,i.exchange_mic,i.currency,
 s.price_source,m.market_open,m.expected_date,
 CASE WHEN i.exchange_mic='XHKG' THEN sb.is_open END AS southbound_open,
 max(p.price_date) OVER (PARTITION BY s.list_code,i.exchange_mic,s.price_source) AS latest_peer_date,
 p.price_version,p.price_date,pricing_day-p.price_date AS price_age_days,p.last_close,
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
 CROSS JOIN hkd f
), valued AS (
 SELECT *,CASE WHEN price_status IN ('same_day','closed_carried') THEN last_close END AS close
 FROM prices
), results AS (
 SELECT *,CASE WHEN list_code<>'benchmark' THEN close*fx_cny END AS close_cny FROM valued
)
SELECT to_json({day:$1,prices:(SELECT list(results ORDER BY list_code,symbol) FROM results),
 hkd:(SELECT hkd FROM hkd),actions:(SELECT list(actions ORDER BY action_date,symbol,source_record_id) FROM actions),
 calendar:(SELECT checkpoint_value::JSON->'artifacts' FROM meta.checkpoint
 WHERE source='public' AND dataset='portfolio_market' AND checkpoint_key='current')})::VARCHAR
