-- dynamic table

CREATE OR REPLACE DYNAMIC TABLE MART.dt_trial_balance_monthly
    TARGET_LAG = '1 minute'
    WAREHOUSE = LEDGERSNOW_WH
    REFRESH_MODE = INCREMENTAL
AS
SELECT
    period,
    account_id,
    SUM(debit_cents) AS debit_cents,
    SUM(credit_cents) AS credit_cents,
    SUM(debit_cents) - SUM(credit_cents) AS balance_cents,
    COUNT(*) AS line_count
FROM CORE.journal_lines
GROUP BY period, account_id;
