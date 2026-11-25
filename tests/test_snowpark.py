import csv
import os
import re
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from synthbiz.generate import Dataset

from ledgersnow.snow.sp_reconcile import ReconcileError, check_period, reconcile
from ledgersnow.snow.udf_aging import aging_bucket

try:
    import snowflake.snowpark  # noqa: F401
except ImportError:
    if os.environ.get("CI"):
        raise
    pytest.skip(
        "install the dev extra: it holds snowflake-snowpark-python[localtest]",
        allow_module_level=True,
    )

from snowflake.snowpark import Session  # noqa: E402
from snowflake.snowpark.functions import call_udf, col  # noqa: E402
from snowflake.snowpark.types import (  # noqa: E402
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
)

CORE_TYPE = StructType(
    [
        StructField("LINE_ID", StringType()),
        StructField("PERIOD", StringType()),
        StructField("DEBIT_CENTS", LongType()),
        StructField("CREDIT_CENTS", LongType()),
    ]
)
RESULT_TYPE = StructType(
    [
        StructField("PERIOD", StringType()),
        StructField("LINE_COUNT", LongType()),
        StructField("DEBIT_CENTS", LongType()),
        StructField("CREDIT_CENTS", LongType()),
        StructField("DIFFERENCE_CENTS", LongType()),
    ]
)

Line = tuple[str, str, int, int]


@pytest.fixture(scope="module")
def session() -> Session:
    made: Session = Session.builder.config("local_testing", True).create()
    return made


def reset(session: Session, lines: list[Line]) -> None:
    rows = [list(x) for x in lines]
    frame = session.create_dataframe(rows, schema=CORE_TYPE)
    frame.write.save_as_table("CORE.journal_lines", mode="overwrite")
    empty = session.create_dataframe([], schema=RESULT_TYPE)
    empty.write.save_as_table("META.reconcile_result", mode="overwrite")


def results(session: Session) -> list[tuple[str, int, int, int, int]]:
    rows = session.table("META.reconcile_result").sort(col("PERIOD")).collect()
    return [
        (
            r["PERIOD"],
            r["LINE_COUNT"],
            r["DEBIT_CENTS"],
            r["CREDIT_CENTS"],
            r["DIFFERENCE_CENTS"],
        )
        for r in rows
    ]


HAND = [
    ("A1", "2026-01", 100, 0),
    ("A2", "2026-01", 0, 60),
    ("A3", "2026-01", 0, 40),
    ("B1", "2026-02", 50, 0),
]


def test_reconcile_hand_derived(session: Session) -> None:
    reset(session, HAND)
    assert reconcile(session, "2026-01") == (
        "period 2026-01: 3 lines, debit 100, credit 100, difference 0"
    )
    assert reconcile(session, "2026-02") == (
        "period 2026-02: 1 lines, debit 50, credit 0, difference 50"
    )
    assert results(session) == [
        ("2026-01", 3, 100, 100, 0),
        ("2026-02", 1, 50, 0, 50),
    ]


def test_reconcile_twice_keeps_one_row_and_follows_new_data(session: Session) -> None:
    reset(session, HAND)
    reconcile(session, "2026-02")
    reconcile(session, "2026-02")
    assert results(session) == [("2026-02", 1, 50, 0, 50)]
    reset(session, HAND + [("B2", "2026-02", 0, 20)])
    session.create_dataframe(
        [["2026-02", 9, 9, 9, 9]], schema=RESULT_TYPE
    ).write.save_as_table("META.reconcile_result", mode="append")
    summary = reconcile(session, "2026-02")
    assert summary == "period 2026-02: 2 lines, debit 50, credit 20, difference 30"
    assert results(session) == [("2026-02", 2, 50, 20, 30)]


def test_reconcile_empty_period(session: Session) -> None:
    reset(session, HAND)
    assert reconcile(session, "2030-12") == (
        "period 2030-12: no lines found, wrote a row of zeros"
    )
    assert results(session) == [("2030-12", 0, 0, 0, 0)]


@pytest.mark.parametrize(
    "bad", ["", "2026-1", "2026-13", "2026-00", "26-01", "2026-01 ", "２０２６-01"]
)
def test_reconcile_rejects_bad_period(session: Session, bad: str) -> None:
    reset(session, HAND)
    message = f"period must look like YYYY-MM, got {bad!r}"
    with pytest.raises(ReconcileError, match=re.escape(message)):
        reconcile(session, bad)
    assert results(session) == []


def test_check_period_non_text_and_long_value() -> None:
    with pytest.raises(
        ReconcileError, match=re.escape("period must look like YYYY-MM, got None")
    ):
        check_period(None)
    shown = repr("x" * 500)[:40]
    message = f"period must look like YYYY-MM, got {shown}"
    with pytest.raises(ReconcileError, match=re.escape(message) + "$"):
        check_period("x" * 500)
    assert check_period("2026-12") == "2026-12"


def test_reconcile_on_synthbiz_lines(
    session: Session, dataset: Dataset, source_dir: Path
) -> None:
    with (source_dir / "journal_lines.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    lines = [
        (r["line_id"], r["period"], int(r["debit_cents"]), int(r["credit_cents"]))
        for r in rows
    ]
    assert len(lines) > 0
    reset(session, lines)
    periods = sorted({x[1] for x in lines})
    assert len(periods) == 3
    for period in periods:
        reconcile(session, period)
    expected = []
    for period in periods:
        mine = [x for x in lines if x[1] == period]
        debit = sum(x[2] for x in mine)
        credit = sum(x[3] for x in mine)
        expected.append((period, len(mine), debit, credit, debit - credit))
    assert results(session) == expected
    assert all(r[1] > 0 for r in expected)


line_strategy = st.tuples(
    st.text(alphabet="ABCDEFGH", min_size=1, max_size=4),
    st.sampled_from(["2026-01", "2026-02", "2026-03"]),
    st.integers(min_value=0, max_value=10**9),
    st.integers(min_value=0, max_value=10**9),
)


@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    lines=st.lists(line_strategy, max_size=12),
    period=st.sampled_from(["2026-01", "2026-02", "2026-03", "2026-04"]),
)
def test_reconcile_matches_plain_python(
    session: Session, lines: list[Line], period: str
) -> None:
    reset(session, lines)
    mine = [x for x in lines if x[1] == period]
    debit = sum(x[2] for x in mine)
    credit = sum(x[3] for x in mine)
    summary = reconcile(session, period)
    if mine:
        assert summary == (
            f"period {period}: {len(mine)} lines, debit {debit}, "
            f"credit {credit}, difference {debit - credit}"
        )
    else:
        assert summary == f"period {period}: no lines found, wrote a row of zeros"
    assert results(session) == [(period, len(mine), debit, credit, debit - credit)]


BOUNDARIES = [
    (-1000, "NOT_DUE"),
    (-1, "NOT_DUE"),
    (0, "0_30"),
    (30, "0_30"),
    (31, "31_60"),
    (60, "31_60"),
    (61, "61_90"),
    (90, "61_90"),
    (91, "91_PLUS"),
    (100000, "91_PLUS"),
    (None, None),
]


@pytest.mark.parametrize(("days", "expected"), BOUNDARIES)
def test_aging_bucket_boundaries(days: int | None, expected: str | None) -> None:
    assert aging_bucket(days) == expected


@given(st.integers(min_value=-(10**6), max_value=10**6))
def test_aging_bucket_is_monotone(days: int) -> None:
    order = ["NOT_DUE", "0_30", "31_60", "61_90", "91_PLUS"]
    now = aging_bucket(days)
    later = aging_bucket(days + 1)
    assert now is not None
    assert later is not None
    assert order.index(later) >= order.index(now)


def test_aging_bucket_as_registered_function(session: Session) -> None:
    session.udf.register(
        lambda days: aging_bucket(days),
        name="AGING_BUCKET",
        return_type=StringType(),
        input_types=[IntegerType()],
        replace=True,
    )
    values = [d for d, _ in BOUNDARIES]
    frame = session.create_dataframe([[d] for d in values], schema=["DAYS"])
    got = frame.select(col("DAYS"), call_udf("AGING_BUCKET", col("DAYS")).alias("B"))
    rows = got.collect()
    assert [r["B"] for r in rows] == [b for _, b in BOUNDARIES]
    assert len(rows) == len(BOUNDARIES)
