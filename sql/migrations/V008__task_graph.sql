-- task graph

CREATE TASK IF NOT EXISTS CORE.task_ledger_root
    SCHEDULE = '1 MINUTE'
    WHEN SYSTEM$STREAM_HAS_DATA('RAW.JOURNAL_LINES_STREAM')
AS
    SELECT 1;

CREATE TASK IF NOT EXISTS CORE.task_merge_journal_lines
    AFTER CORE.task_ledger_root
AS
    MERGE INTO CORE.journal_lines AS t
    USING (
        SELECT
            line_id, je_id, line_no, posting_date, period, account_id,
            debit_cents, credit_cents, memo, source_type, source_id,
            created_by, approved_by, _batch_id, _loaded_at
        FROM RAW.journal_lines_stream
        WHERE METADATA$ACTION = 'INSERT'
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY line_id
            ORDER BY _loaded_at DESC, _file_name DESC, _file_row_number DESC
        ) = 1
    ) AS s
    ON t.line_id = s.line_id
    WHEN MATCHED AND s._loaded_at >= t._loaded_at THEN UPDATE SET
        je_id = s.je_id, line_no = s.line_no, posting_date = s.posting_date,
        period = s.period, account_id = s.account_id,
        debit_cents = s.debit_cents, credit_cents = s.credit_cents,
        memo = s.memo, source_type = s.source_type, source_id = s.source_id,
        created_by = s.created_by, approved_by = s.approved_by,
        _batch_id = s._batch_id, _loaded_at = s._loaded_at
    WHEN NOT MATCHED THEN INSERT (
        line_id, je_id, line_no, posting_date, period, account_id,
        debit_cents, credit_cents, memo, source_type, source_id,
        created_by, approved_by, _batch_id, _loaded_at
    ) VALUES (
        s.line_id, s.je_id, s.line_no, s.posting_date, s.period, s.account_id,
        s.debit_cents, s.credit_cents, s.memo, s.source_type, s.source_id,
        s.created_by, s.approved_by, s._batch_id, s._loaded_at
    );

ALTER TASK CORE.task_merge_journal_lines RESUME;
ALTER TASK CORE.task_ledger_root RESUME;
