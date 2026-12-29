CREATE SEQUENCE meta.daily_receipt_id_seq START 1;

CREATE TABLE meta.daily_receipt(
    observation_id BIGINT PRIMARY KEY, version_id BIGINT NOT NULL,
    ingest_run_id BIGINT NOT NULL, recorded_at TIMESTAMPTZ DEFAULT current_timestamp NOT NULL
);

-- 每次取数保留原时点，报价准入仍由消费端核对运行状态、收盘时间及信息截止。
CREATE VIEW market.quote_evidence AS
    SELECT r.observation_id,b.instrument_id,b.trade_date,b.open,b.high,b.low,b.close,
           b.volume,b.amount,b.up_count,b.down_count,b.source,r.ingest_run_id,r.recorded_at
    FROM meta.daily_receipt r JOIN (
        SELECT instrument_id,trade_date,source,open,high,low,close,volume,amount,up_count,down_count,version_id
        FROM market.ohlcv_daily
        UNION ALL SELECT * FROM market.ohlcv_archive
    ) b USING(version_id);
