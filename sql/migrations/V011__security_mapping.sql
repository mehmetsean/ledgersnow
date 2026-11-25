-- role to source type map

CREATE TABLE IF NOT EXISTS SECURITY.role_source_map (
    role_name VARCHAR,
    allowed_source_type VARCHAR,
    PRIMARY KEY (role_name, allowed_source_type)
);

INSERT INTO SECURITY.role_source_map (role_name, allowed_source_type) VALUES
    ('LEDGER_LOADER', 'AP_INVOICE'),
    ('LEDGER_LOADER', 'AP_PAYMENT'),
    ('LEDGER_LOADER', 'AR_INVOICE'),
    ('LEDGER_LOADER', 'AR_RECEIPT'),
    ('LEDGER_LOADER', 'MANUAL'),
    ('LEDGER_LOADER', 'OPENING'),
    ('LEDGER_ANALYST', 'AP_INVOICE'),
    ('LEDGER_ANALYST', 'AP_PAYMENT'),
    ('LEDGER_ANALYST', 'AR_INVOICE'),
    ('LEDGER_ANALYST', 'AR_RECEIPT'),
    ('LEDGER_ANALYST', 'MANUAL'),
    ('LEDGER_ANALYST', 'OPENING'),
    ('LEDGER_VIEWER', 'AP_INVOICE'),
    ('LEDGER_VIEWER', 'AP_PAYMENT'),
    ('LEDGER_VIEWER', 'AR_INVOICE'),
    ('LEDGER_VIEWER', 'AR_RECEIPT');
