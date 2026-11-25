-- pipe

CREATE PIPE IF NOT EXISTS RAW.journal_lines_pipe
    AUTO_INGEST = FALSE
AS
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
    FROM @RAW.ledger_stage/journal_lines/
)
FILE_FORMAT = (FORMAT_NAME = 'RAW.LEDGER_CSV');
