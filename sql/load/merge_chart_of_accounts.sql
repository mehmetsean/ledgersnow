-- merge accounts

MERGE INTO CORE.chart_of_accounts AS t
USING (
    SELECT
        account_id, account_name, account_type, normal_balance, role,
        _batch_id, _loaded_at
    FROM RAW.chart_of_accounts
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY account_id
        ORDER BY _loaded_at DESC, _file_name DESC, _file_row_number DESC
    ) = 1
) AS s
ON t.account_id = s.account_id
WHEN MATCHED AND s._loaded_at >= t._loaded_at THEN UPDATE SET
    account_name = s.account_name, account_type = s.account_type,
    normal_balance = s.normal_balance, role = s.role,
    _batch_id = s._batch_id, _loaded_at = s._loaded_at
WHEN NOT MATCHED THEN INSERT (
    account_id, account_name, account_type, normal_balance, role,
    _batch_id, _loaded_at
) VALUES (
    s.account_id, s.account_name, s.account_type, s.normal_balance, s.role,
    s._batch_id, s._loaded_at
);
