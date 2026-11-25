-- landing tables

CREATE SCHEMA IF NOT EXISTS RAW;
CREATE SCHEMA IF NOT EXISTS CORE;
CREATE SCHEMA IF NOT EXISTS MART;
CREATE SCHEMA IF NOT EXISTS SECURITY;
CREATE SCHEMA IF NOT EXISTS META;

CREATE TABLE IF NOT EXISTS RAW.chart_of_accounts (
    account_id VARCHAR,
    account_name VARCHAR,
    account_type VARCHAR,
    normal_balance VARCHAR,
    role VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.journal_lines (
    line_id VARCHAR,
    je_id VARCHAR,
    line_no NUMBER(18,0),
    posting_date DATE,
    period VARCHAR,
    account_id VARCHAR,
    debit_cents NUMBER(18,0),
    credit_cents NUMBER(18,0),
    memo VARCHAR,
    source_type VARCHAR,
    source_id VARCHAR,
    created_by VARCHAR,
    approved_by VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.vendors (
    vendor_id VARCHAR,
    vendor_name VARCHAR,
    category VARCHAR,
    terms_days NUMBER(18,0),
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.ap_invoices (
    invoice_id VARCHAR,
    vendor_id VARCHAR,
    invoice_number VARCHAR,
    invoice_date DATE,
    due_date DATE,
    amount_cents NUMBER(18,0),
    expense_account_id VARCHAR,
    je_id VARCHAR,
    created_by VARCHAR,
    approved_by VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.ap_payments (
    payment_id VARCHAR,
    vendor_id VARCHAR,
    invoice_id VARCHAR,
    payment_date DATE,
    amount_cents NUMBER(18,0),
    method VARCHAR,
    je_id VARCHAR,
    created_by VARCHAR,
    approved_by VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.customers (
    customer_id VARCHAR,
    customer_name VARCHAR,
    terms_days NUMBER(18,0),
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.ar_invoices (
    invoice_id VARCHAR,
    customer_id VARCHAR,
    invoice_number VARCHAR,
    invoice_date DATE,
    due_date DATE,
    amount_cents NUMBER(18,0),
    je_id VARCHAR,
    created_by VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.ar_receipts (
    receipt_id VARCHAR,
    customer_id VARCHAR,
    invoice_id VARCHAR,
    receipt_date DATE,
    amount_cents NUMBER(18,0),
    je_id VARCHAR,
    created_by VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.bank_transactions (
    bank_txn_id VARCHAR,
    bank_date DATE,
    amount_cents NUMBER(18,0),
    ref_type VARCHAR,
    ref_id VARCHAR,
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);

CREATE TABLE IF NOT EXISTS RAW.reconciling_items (
    month_end DATE,
    item_type VARCHAR,
    ref_type VARCHAR,
    ref_id VARCHAR,
    gl_date DATE,
    bank_date DATE,
    amount_cents NUMBER(18,0),
    _batch_id VARCHAR,
    _file_name VARCHAR,
    _file_row_number NUMBER(18,0),
    _loaded_at TIMESTAMP_NTZ
);
