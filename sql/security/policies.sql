-- masking policy

CREATE OR REPLACE MASKING POLICY SECURITY.mask_created_by AS (val VARCHAR)
RETURNS VARCHAR ->
    CASE WHEN IS_ROLE_IN_SESSION('LEDGER_ANALYST') THEN val ELSE '***MASKED***' END;

-- row access policy

CREATE OR REPLACE ROW ACCESS POLICY SECURITY.rap_source_type AS (src VARCHAR)
RETURNS BOOLEAN ->
    EXISTS (
        SELECT 1 FROM SECURITY.role_source_map m
        WHERE m.allowed_source_type = src AND IS_ROLE_IN_SESSION(m.role_name)
    );

-- attach

ALTER TABLE CORE.journal_lines MODIFY COLUMN created_by SET MASKING POLICY SECURITY.mask_created_by;
ALTER TABLE CORE.journal_lines ADD ROW ACCESS POLICY SECURITY.rap_source_type ON (source_type);
