-- json copy of chart_of_accounts

CREATE TABLE IF NOT EXISTS RAW.chart_of_accounts_json (
    doc VARIANT,
    _file_name VARCHAR,
    _loaded_at TIMESTAMP_NTZ
);

CREATE OR REPLACE VIEW MART.chart_of_accounts_json_flat AS
SELECT
    j._file_name,
    f.value:account_id::VARCHAR AS account_id,
    f.value:account_name::VARCHAR AS account_name,
    f.value:account_type::VARCHAR AS account_type,
    f.value:normal_balance::VARCHAR AS normal_balance,
    f.value:role::VARCHAR AS role
FROM RAW.chart_of_accounts_json j,
    LATERAL FLATTEN(INPUT => j.doc) f;
