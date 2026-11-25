-- bulk load

COPY INTO RAW.journal_lines (
    line_id, je_id, line_no, posting_date, period, account_id,
    debit_cents, credit_cents, memo, source_type, source_id,
    created_by, approved_by,
    _file_name, _file_row_number, _loaded_at
)
FROM (
    SELECT
        $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13,
        METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, CURRENT_TIMESTAMP()
    FROM @RAW.ledger_stage
)
FILE_FORMAT = (FORMAT_NAME = 'RAW.LEDGER_CSV')
PATTERN = 'journal_lines.*[.]csv'
ON_ERROR = ABORT_STATEMENT;

COPY INTO RAW.journal_lines (
    line_id, je_id, line_no, posting_date, period, account_id,
    debit_cents, credit_cents, memo, source_type, source_id,
    created_by, approved_by,
    _file_name, _file_row_number, _loaded_at
)
FROM (
    SELECT
        $1:line_id, $1:je_id, $1:line_no, $1:posting_date, $1:period,
        $1:account_id, $1:debit_cents, $1:credit_cents, $1:memo,
        $1:source_type, $1:source_id, $1:created_by, $1:approved_by,
        METADATA$FILENAME, METADATA$FILE_ROW_NUMBER, CURRENT_TIMESTAMP()
    FROM @RAW.ledger_stage
)
FILE_FORMAT = (FORMAT_NAME = 'RAW.LEDGER_PARQUET')
PATTERN = 'journal_lines.*[.]parquet'
ON_ERROR = ABORT_STATEMENT;
