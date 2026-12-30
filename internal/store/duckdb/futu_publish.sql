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
