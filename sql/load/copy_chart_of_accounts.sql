-- bulk load

COPY INTO RAW.chart_of_accounts (
    account_id, account_name, account_type, normal_balance, role,
    _file_name, _file_row_number, _loaded_at
)
FROM (
    SELECT
        $1, $2, $3, $4, $5,
        METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, CURRENT_TIMESTAMP()
    FROM @RAW.ledger_stage
)
FILE_FORMAT = (FORMAT_NAME = 'RAW.LEDGER_CSV')
PATTERN = 'chart_of_accounts.*[.]csv'
ON_ERROR = ABORT_STATEMENT;
