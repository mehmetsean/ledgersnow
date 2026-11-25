-- reconcile result

CREATE TABLE IF NOT EXISTS META.reconcile_result (
    period VARCHAR,
    line_count NUMBER(18,0),
    debit_cents NUMBER(18,0),
    credit_cents NUMBER(18,0),
    difference_cents NUMBER(18,0)
);
