CREATE OR REPLACE VIEW market.tracking_status AS
WITH d AS (SELECT instrument_id,source AS provider,count(*) AS daily_rows,max(trade_date) AS last_trade_date,
    countif(history_synced) AS history_rows,min(trade_date) FILTER(history_synced) AS history_from,
    max(trade_date) FILTER(history_synced) AS history_through
    FROM market.ohlcv_daily GROUP BY ALL),
f AS (SELECT instrument_id,source AS provider,count(*) AS statements,
    max(report_period) FILTER(statement_type IN ('combined','income')) AS income_through,
    max(report_period) FILTER(statement_type IN ('combined','balance')) AS balance_through,
    max(report_period) FILTER(statement_type IN ('combined','cashflow')) AS cashflow_through
    FROM fundamental.report GROUP BY ALL),
a AS (SELECT c.instrument_id,c.source AS provider,count(*) AS actions,
    countif(c.action_date>d.history_through) AS after_history
    FROM market.corporate_action c LEFT JOIN d ON c.instrument_id=d.instrument_id AND c.source=d.provider GROUP BY ALL),
capital AS (
    SELECT s.instrument_id,s.source AS provider,s.effective_date AS capital_date,
        CASE WHEN min(total_shares)=max(total_shares) THEN min(total_shares) END AS total_shares,
        CASE WHEN min(float_shares)=max(float_shares) THEN min(float_shares) END AS float_shares
    FROM market.share_capital s JOIN d ON s.instrument_id=d.instrument_id AND s.source=d.provider
    WHERE s.effective_date<=d.history_through
    GROUP BY s.instrument_id,s.source,s.effective_date
    QUALIFY row_number() OVER (PARTITION BY s.instrument_id,s.source ORDER BY s.effective_date DESC)=1
)
SELECT w.*,coalesce(d.daily_rows,0) AS daily_rows,d.last_trade_date,coalesce(f.statements,0) AS statements,
    f.income_through,f.balance_through,f.cashflow_through,coalesce(a.actions,0) AS actions,
    coalesce(d.history_rows,0) AS history_rows,d.history_from,d.history_through,
    CASE WHEN d.history_through IS NOT NULL THEN coalesce(a.after_history,0) END AS actions_after_history,
    capital.capital_date,capital.total_shares,capital.float_shares
FROM classification.watchlist w LEFT JOIN d USING(instrument_id,provider)
LEFT JOIN f USING(instrument_id,provider) LEFT JOIN a USING(instrument_id,provider)
LEFT JOIN capital USING(instrument_id,provider);
