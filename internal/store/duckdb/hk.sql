CREATE TABLE core.hk_tracking(
    code VARCHAR PRIMARY KEY CHECK(regexp_full_match(code,'[0-9]{5}')),
    instrument_id BIGINT UNIQUE NOT NULL, research_group VARCHAR NOT NULL,
    membership_date DATE NOT NULL, membership_sha256 VARCHAR NOT NULL
);

-- 按报告存放原币种项目。余额和流量分表，报告期末不代表发布时间。
CREATE TABLE fundamental.futu_statement(
    instrument_id BIGINT, statement_type VARCHAR, report_period DATE, period_type INTEGER,
    fiscal_year INTEGER NOT NULL, period_text VARCHAR NOT NULL, currency VARCHAR NOT NULL,
    accounting_standards VARCHAR, structure_name VARCHAR, auditor_report VARCHAR,
    items STRUCT(field_id BIGINT,display_name VARCHAR,value_type VARCHAR,data DECIMAL(38,12))[] NOT NULL,
    artifact_id BIGINT NOT NULL, report_index INTEGER NOT NULL, ingest_run_id BIGINT NOT NULL,
    PRIMARY KEY(instrument_id,statement_type,report_period,period_type),
    CHECK (statement_type IN ('income','balance','cashflow') AND period_type IN (1,5,6,7)),
    CHECK (regexp_full_match(currency,'[A-Z]{3}') AND len(items)>0)
);

CREATE TABLE market.futu_rehab(
    instrument_id BIGINT, ex_div_date DATE, action_types VARCHAR[] NOT NULL, description VARCHAR,
    per_cash_div DECIMAL(30,12), forward_a DOUBLE NOT NULL, forward_b DOUBLE NOT NULL,
    backward_a DOUBLE NOT NULL, backward_b DOUBLE NOT NULL, artifact_id BIGINT NOT NULL,
    ingest_run_id BIGINT NOT NULL, PRIMARY KEY(instrument_id,ex_div_date),
    CHECK (len(action_types)>0 AND forward_a>0 AND backward_a>0)
);

CREATE VIEW market.hk_tracking_status AS
WITH d AS (SELECT instrument_id, count(*) AS daily_rows,max(trade_date) AS last_trade_date
    FROM market.ohlcv_daily WHERE source='futu' GROUP BY instrument_id),
f AS (SELECT instrument_id,count(*) AS statements,
    max(report_period) FILTER(statement_type='income') AS income_through,
    max(report_period) FILTER(statement_type='balance') AS balance_through,
    max(report_period) FILTER(statement_type='cashflow') AS cashflow_through
    FROM fundamental.futu_statement GROUP BY instrument_id),
a AS (SELECT instrument_id,count(*) AS actions FROM market.futu_rehab GROUP BY instrument_id)
SELECT w.code,i.name,w.research_group,w.membership_date,w.instrument_id,
    d.daily_rows,d.last_trade_date,f.statements,f.income_through,f.balance_through,f.cashflow_through,
    coalesce(a.actions,0) AS actions
FROM core.hk_tracking w JOIN core.instrument i USING(instrument_id)
LEFT JOIN d USING(instrument_id) LEFT JOIN f USING(instrument_id) LEFT JOIN a USING(instrument_id);
