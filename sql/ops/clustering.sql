-- optional
ALTER TABLE CORE.journal_lines CLUSTER BY (period, account_id);
