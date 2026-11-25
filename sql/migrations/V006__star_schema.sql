-- star schema

CREATE OR REPLACE VIEW MART.dim_account AS
SELECT
    account_id,
    account_name,
    account_type,
    normal_balance,
    role
FROM CORE.chart_of_accounts;

CREATE OR REPLACE VIEW MART.dim_period AS
SELECT
    period,
    CAST(SUBSTR(period, 1, 4) AS NUMBER(4,0)) AS year,
    CAST(SUBSTR(period, 6, 2) AS NUMBER(2,0)) AS month,
    MIN(posting_date) AS first_posting_date,
    MAX(posting_date) AS last_posting_date
FROM CORE.journal_lines
GROUP BY period;

CREATE OR REPLACE VIEW MART.fct_gl_line AS
SELECT
    line_id,
    je_id,
    line_no,
    posting_date,
    period,
    account_id,
    debit_cents,
    credit_cents,
    debit_cents - credit_cents AS net_cents,
    source_type,
    created_by,
    approved_by
FROM CORE.journal_lines;
