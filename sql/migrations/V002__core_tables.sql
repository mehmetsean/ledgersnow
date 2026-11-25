-- core tables

CREATE TABLE IF NOT EXISTS CORE.chart_of_accounts (
    account_id VARCHAR,
    account_name VARCHAR,
    account_type VARCHAR,
    normal_balance VARCHAR,
    role VARCHAR,
    _batch_id VARCHAR,
    _loaded_at TIMESTAMP_NTZ,
    PRIMARY KEY (account_id)
);

CREATE TABLE IF NOT EXISTS CORE.journal_lines (
    line_id VARCHAR,
    je_id VARCHAR,
    line_no NUMBER(18,0),
    posting_date DATE,
    period VARCHAR,
    account_id VARCHAR,
    debit_cents NUMBER(18,0),
    credit_cents NUMBER(18,0),
    memo VARCHAR,
    source_type VARCHAR,
    source_id VARCHAR,
    created_by VARCHAR,
    approved_by VARCHAR,
    _batch_id VARCHAR,
    _loaded_at TIMESTAMP_NTZ,
    PRIMARY KEY (line_id)
);
