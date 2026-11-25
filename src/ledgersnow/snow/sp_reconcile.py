from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from snowflake.snowpark import Session

SOURCE = "CORE.journal_lines"
TARGET = "META.reconcile_result"
PERIOD_RE = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
RESULT_COLUMNS = [
    "PERIOD",
    "LINE_COUNT",
    "DEBIT_CENTS",
    "CREDIT_CENTS",
    "DIFFERENCE_CENTS",
]


class ReconcileError(ValueError):
    pass


def check_period(period: object) -> str:
    if not isinstance(period, str) or PERIOD_RE.fullmatch(period) is None:
        shown = repr(period)[:40]
        raise ReconcileError(f"period must look like YYYY-MM, got {shown}")
    return period


def reconcile(session: Session, period: str) -> str:
    from snowflake.snowpark.functions import (
        col,
        count,
        lit,
        when_matched,
        when_not_matched,
    )
    from snowflake.snowpark.functions import sum as sum_

    check_period(period)
    lines = session.table(SOURCE).filter(col("PERIOD") == lit(period))
    row = lines.agg(
        count(lit(1)).alias("LINE_COUNT"),
        sum_(col("DEBIT_CENTS")).alias("DEBIT_CENTS"),
        sum_(col("CREDIT_CENTS")).alias("CREDIT_CENTS"),
    ).collect()[0]
    line_count = int(row["LINE_COUNT"])
    debit = int(row["DEBIT_CENTS"] or 0)
    credit = int(row["CREDIT_CENTS"] or 0)
    difference = debit - credit
    new = session.create_dataframe(
        [[period, line_count, debit, credit, difference]], schema=RESULT_COLUMNS
    )
    target = session.table(TARGET)
    target.merge(
        new,
        target["PERIOD"] == new["PERIOD"],
        [
            when_matched().update({c: new[c] for c in RESULT_COLUMNS[1:]}),
            when_not_matched().insert({c: new[c] for c in RESULT_COLUMNS}),
        ],
    )
    if line_count == 0:
        return f"period {period}: no lines found, wrote a row of zeros"
    return (
        f"period {period}: {line_count} lines, debit {debit}, "
        f"credit {credit}, difference {difference}"
    )
