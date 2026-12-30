WITH asof_day AS (SELECT $1::DATE AS pricing_day),
requested AS (
 SELECT unnest($2::JSON::VARCHAR[]) AS symbol
), instruments AS (
 SELECT instrument_id,symbol,provider AS price_source,list_code
 FROM classification.watchlist
 WHERE $2 IS NULL AND (list_code,provider) IN (('coverage_500','tdx'),('portfolio_funds','tdx'),('portfolio_equities','tdx'),('southbound_100','futu'),('portfolio_hk','futu'))
 UNION ALL
 SELECT DISTINCT d.instrument_id,r.symbol,d.provider,coalesce(w.list_code,'outside')
 FROM requested r JOIN core.instrument_identifier d ON d.identifier_value=r.symbol
 JOIN core.instrument i ON i.instrument_id=d.instrument_id
 LEFT JOIN classification.watchlist w ON w.instrument_id=d.instrument_id AND w.provider=d.provider AND w.symbol=r.symbol
 CROSS JOIN asof_day
 WHERE d.identifier_type='symbol' AND d.is_primary AND (i.instrument_type='equity' OR (d.provider='tdx' AND i.instrument_type='etf'))
 AND (d.valid_from IS NULL OR d.valid_from<=pricing_day) AND (d.valid_to IS NULL OR d.valid_to>pricing_day)
 AND ((d.provider='futu' AND i.exchange_mic='XHKG' AND i.currency='HKD' AND regexp_full_match(r.symbol,'HK[.][0-9]{5}'))
   OR (d.provider='tdx' AND i.currency='CNY' AND ((i.exchange_mic='XSHG' AND regexp_full_match(r.symbol,'sh[0-9]{6}'))
   OR (i.exchange_mic='XSHE' AND regexp_full_match(r.symbol,'sz[0-9]{6}')))))
 UNION ALL
 SELECT instrument_id,identifier_value,'tencent','benchmark'
 FROM core.instrument_identifier
 WHERE (provider,identifier_value) IN (('tdx','sh000300'),('tencent','hkHSI'))
 AND identifier_type='symbol' AND valid_to IS NULL AND is_primary
 UNION ALL
 SELECT instrument_id,identifier_value,provider,'benchmark'
 FROM core.instrument_identifier
 WHERE $4::DATE IS NOT NULL AND (provider,identifier_value) IN (('csindex','H00300'),('hsi','HSIGTR'))
 AND identifier_type='symbol' AND valid_to IS NULL AND is_primary
), securities AS (
 SELECT *, CASE WHEN list_code='benchmark' THEN symbol
                WHEN price_source='futu' THEN substr(symbol,4)||'.HK'
                ELSE substr(symbol,3)||'.'||upper(left(symbol,2)) END AS ticker
 FROM instruments
), sessions AS (
 SELECT exchange_mic, max(is_open) FILTER (trade_date=pricing_day) AS market_open,
 max(trade_date) FILTER (is_open) AS expected_date
 FROM market.trading_calendar,asof_day
 WHERE source='hkex' AND trade_date<=pricing_day GROUP BY exchange_mic
), recent AS (
 SELECT instrument_id,source AS price_source,min(trade_date) AS first_price_date,max(trade_date) AS price_date,
 arg_max_null(version_id,trade_date) AS price_version,arg_max_null(close,trade_date) AS last_close
 FROM market.ohlcv_daily,asof_day
 WHERE history_synced AND close>0 AND volume IS DISTINCT FROM 0 AND trade_date<=pricing_day AND instrument_id IN (SELECT instrument_id FROM securities)
 GROUP BY instrument_id,source
), hkd AS (
 SELECT fixing_date,age_days,status,value,release_id FROM market.fx_rates_for_dates($1,$1) WHERE base_currency='HKD'
), actions AS (
 SELECT s.ticker AS symbol,a.action_date,a.action_type,a.source,a.source_action_types,a.cash_dividend_per_10,
 a.special_dividend_per_10,a.distribution_currency,a.bonus_or_split_per_10,a.rights_per_10,
 a.scale_factor,a.description,a.payable_date,a.ingest_run_id,a.source_record_id
 FROM market.corporate_action a JOIN securities s ON s.instrument_id=a.instrument_id AND a.source=s.price_source
 WHERE a.action_date>$3::DATE AND a.action_date<=$1::DATE
), prices AS (
 SELECT s.list_code,s.ticker AS symbol,i.name,i.instrument_id,i.instrument_type,IF(i.instrument_type='equity',i.company_id,NULL) AS company_id,i.exchange_mic,i.currency,
 s.price_source,m.market_open,m.expected_date,
 CASE WHEN i.exchange_mic='XHKG' THEN sb.is_open END AS southbound_open,
 max(p.price_date) OVER (PARTITION BY s.list_code,i.exchange_mic,s.price_source) AS latest_peer_date,
 p.price_version,p.price_date,
 CASE WHEN s.list_code IN ('portfolio_hk','southbound_100','portfolio_funds','portfolio_equities','coverage_500') AND $2 IS NOT NULL AND p.first_price_date IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM core.instrument_identifier x WHERE x.provider=s.price_source
    AND x.identifier_type='symbol' AND x.identifier_value=s.symbol AND x.instrument_id<>s.instrument_id)
 THEN greatest(p.first_price_date,i.list_date,(SELECT max(x.valid_from) FROM core.instrument_identifier x
     WHERE x.provider=s.price_source AND x.identifier_type='symbol' AND x.identifier_value=s.symbol
       AND x.instrument_id=s.instrument_id AND x.is_primary AND (x.valid_from IS NULL OR x.valid_from<=pricing_day))) END AS verified_from,pricing_day-p.price_date AS price_age_days,p.last_close,
 CASE WHEN i.list_date>pricing_day THEN 'before_listing'
      WHEN i.delist_date<=pricing_day THEN 'delisted'
      WHEN p.price_date IS NULL THEN 'no_history'
      WHEN m.market_open IS NULL OR m.expected_date IS NULL THEN 'last_available'
      WHEN p.price_date>m.expected_date THEN 'calendar_conflict'
      WHEN p.price_date<m.expected_date THEN 'last_available'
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
 SELECT *,CASE WHEN price_status IN ('same_day','closed_carried','last_available') THEN last_close END AS close
 FROM prices
), results AS (
 SELECT *,CASE WHEN list_code<>'benchmark' THEN close*fx_cny END AS close_cny FROM valued
), calendar_days AS (
 SELECT exchange_mic,trade_date AS day,
   max(trade_date) FILTER (is_open) OVER (PARTITION BY exchange_mic ORDER BY trade_date) AS expected
 FROM market.trading_calendar WHERE source='hkex' AND trade_date<=$1::DATE AND $4::DATE IS NOT NULL
), daily AS (
 SELECT f.day,f.value AS fx,f.fixing_date,s.ticker AS symbol,i.instrument_id,s.price_source,
        c.expected
 FROM market.fx_rates_for_dates($4,$1) f CROSS JOIN securities s
 JOIN core.instrument i ON s.instrument_id=i.instrument_id
 LEFT JOIN calendar_days c ON c.exchange_mic=i.exchange_mic AND c.day=f.day
 WHERE f.base_currency='HKD' AND (i.list_date IS NULL OR i.list_date<=f.day)
 AND (i.delist_date IS NULL OR i.delist_date>f.day) AND (s.list_code='benchmark' OR EXISTS (
   SELECT 1 FROM core.instrument_identifier x WHERE x.instrument_id=s.instrument_id
   AND x.provider=s.price_source AND x.identifier_type='symbol' AND x.is_primary AND x.identifier_value=s.symbol
   AND (x.valid_from IS NULL OR x.valid_from<=f.day) AND (x.valid_to IS NULL OR x.valid_to>f.day)))
), marks AS (
 SELECT d.day,d.fx,d.fixing_date,d.symbol,any_value(d.instrument_id) AS instrument_id,bool_and(d.expected=d.day) AS tradeday,
   CASE WHEN count(*)=1 THEN any_value(CASE WHEN b.trade_date=d.expected AND b.close>0 AND
        b.volume IS DISTINCT FROM 0 THEN b.close END) END AS close
 FROM daily d ASOF LEFT JOIN (SELECT * FROM market.ohlcv_daily WHERE history_synced AND trade_date<=$1::DATE
       AND instrument_id IN (SELECT instrument_id FROM securities)) b
 ON b.instrument_id=d.instrument_id AND b.source=d.price_source AND d.day>=b.trade_date
 GROUP BY d.day,d.fx,d.fixing_date,d.symbol
), history AS (
 SELECT day,fx,fixing_date,(SELECT is_open FROM market.trading_calendar c WHERE c.source='hkex_southbound' AND c.exchange_mic='XHKG' AND c.trade_date=marks.day) AS southbound_open,map_from_entries(list((symbol,{instrument_id:instrument_id,close:close,tradeday:tradeday}) ORDER BY symbol)) AS prices
 FROM marks GROUP BY day,fx,fixing_date
)
SELECT to_json({day:$1,history:(SELECT list(history ORDER BY day) FROM history),prices:(SELECT list(results ORDER BY list_code,symbol) FROM results),
 hkd:(SELECT hkd FROM hkd),actions:(SELECT list(actions ORDER BY action_date,symbol,source_record_id) FROM actions),
 calendar:(SELECT checkpoint_value::JSON->'artifacts' FROM meta.checkpoint
 WHERE source='public' AND dataset='portfolio_market' AND checkpoint_key='current')})::VARCHAR
