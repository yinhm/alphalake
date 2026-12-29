CREATE TEMP TABLE hk_reports(
    instrument_id BIGINT, statement_type VARCHAR, report_period DATE, period_type INTEGER,
    fiscal_year INTEGER NOT NULL, period_text VARCHAR NOT NULL, currency VARCHAR NOT NULL,
    accounting_standards VARCHAR, structure_name VARCHAR, auditor_report VARCHAR,
    items STRUCT(field_id BIGINT,display_name VARCHAR,value_type VARCHAR,data DECIMAL(38,12))[] NOT NULL,
    artifact_id BIGINT NOT NULL, report_index INTEGER NOT NULL CHECK(report_index BETWEEN 1 AND 65535), ingest_run_id BIGINT NOT NULL,
    PRIMARY KEY(instrument_id,statement_type,report_period,period_type),
    CHECK (statement_type IN ('income','balance','cashflow') AND period_type IN (1,5,6,7)),
    CHECK (period_text=fiscal_year::VARCHAR||'/'||CASE period_type WHEN 1 THEN 'Q1' WHEN 5 THEN 'Q6' WHEN 6 THEN 'Q9' ELSE 'FY' END),
    CHECK (regexp_full_match(currency,'[A-Z]{3}') AND len(items)>0)
);

CREATE TEMP TABLE hk_actions(
    instrument_id BIGINT, ex_div_date DATE, action_types VARCHAR[] NOT NULL, description VARCHAR,
    per_cash_div DECIMAL(30,12), forward_a DOUBLE NOT NULL, forward_b DOUBLE NOT NULL,
    backward_a DOUBLE NOT NULL, backward_b DOUBLE NOT NULL, artifact_id BIGINT NOT NULL,
    ingest_run_id BIGINT NOT NULL, PRIMARY KEY(instrument_id,ex_div_date),
    CHECK (len(action_types)>0 AND forward_a>0 AND backward_a>0 AND isfinite(forward_a) AND isfinite(forward_b) AND isfinite(backward_a) AND isfinite(backward_b)),
    CHECK(per_cash_div*10=round(per_cash_div*10,10))
);
