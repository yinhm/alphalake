CREATE TABLE market.ohlcv_daily(
    instrument_id BIGINT, trade_date DATE, source VARCHAR NOT NULL,
    open DECIMAL(18,6), high DECIMAL(18,6), low DECIMAL(18,6), close DECIMAL(18,6),
    volume BIGINT, amount DECIMAL(30,6), up_count BIGINT, down_count BIGINT,
    version_id BIGINT NOT NULL, history_synced BOOLEAN NOT NULL,
    ingest_run_id BIGINT NOT NULL, ingested_at TIMESTAMPTZ DEFAULT current_timestamp NOT NULL,
    PRIMARY KEY(instrument_id, trade_date)
);

-- 只保留当前行情之外的价格版本，包含旧库仅有取消运行的证据。
CREATE TABLE market.ohlcv_archive AS
    SELECT instrument_id,trade_date,source,open,high,low,close,volume,amount,up_count,down_count,version_id
    FROM market.ohlcv_daily WHERE false;
