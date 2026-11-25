-- snowpark objects

CREATE OR REPLACE PROCEDURE META.reconcile(period VARCHAR)
    RETURNS VARCHAR
    LANGUAGE PYTHON
    RUNTIME_VERSION = '3.12'
    PACKAGES = ('snowflake-snowpark-python')
    IMPORTS = ('@RAW.ledger_stage/sp_reconcile.py')
    HANDLER = 'sp_reconcile.reconcile';

CREATE OR REPLACE FUNCTION META.aging_bucket(days_past_due NUMBER)
    RETURNS VARCHAR
    LANGUAGE PYTHON
    RUNTIME_VERSION = '3.12'
    IMPORTS = ('@RAW.ledger_stage/udf_aging.py')
    HANDLER = 'udf_aging.aging_bucket';
