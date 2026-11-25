import csv
import re
from pathlib import Path

import duckdb
import pytest

from ledgersnow.schema import TABLES, TableSpec, columns

TABLE_NAMES = [
    "chart_of_accounts",
    "journal_lines",
    "vendors",
    "ap_invoices",
    "ap_payments",
    "customers",
    "ar_invoices",
    "ar_receipts",
    "bank_transactions",
    "reconciling_items",
]

JOURNAL_COLUMNS = [
    "line_id",
    "je_id",
    "line_no",
    "posting_date",
    "period",
    "account_id",
    "debit_cents",
    "credit_cents",
    "memo",
    "source_type",
    "source_id",
    "created_by",
    "approved_by",
]


def test_table_names() -> None:
    assert list(TABLES) == TABLE_NAMES


def test_journal_lines_columns_and_key() -> None:
    assert columns("journal_lines") == JOURNAL_COLUMNS
    assert TABLES["journal_lines"] == TableSpec(
        "journal_lines", tuple(JOURNAL_COLUMNS), ("line_id",)
    )


def test_chart_of_accounts_columns() -> None:
    assert columns("chart_of_accounts") == [
        "account_id",
        "account_name",
        "account_type",
        "normal_balance",
        "role",
    ]


def test_composite_key() -> None:
    assert TABLES["reconciling_items"].primary_key == ("month_end", "ref_id")


def test_unknown_table() -> None:
    with pytest.raises(KeyError, match=re.escape("unknown table: 'nope'")):
        columns("nope")


def test_columns_returns_a_copy() -> None:
    first = columns("vendors")
    first.append("extra")
    assert "extra" not in columns("vendors")


def test_columns_match_csv_header(source_dir: Path) -> None:
    checked = 0
    for name, spec in TABLES.items():
        with open(source_dir / f"{name}.csv", encoding="utf-8", newline="") as handle:
            header = next(csv.reader(handle))
        assert header == list(spec.columns), name
        checked += 1
    assert checked == len(TABLE_NAMES)


def test_columns_match_parquet_names(parquet_dir: Path) -> None:
    checked = 0
    for name, spec in TABLES.items():
        path = str(parquet_dir / f"{name}.parquet")
        found = duckdb.connect().execute(
            "SELECT * FROM read_parquet(?) LIMIT 0", [path]
        )
        assert [d[0] for d in found.description] == list(spec.columns), name
        checked += 1
    assert checked == len(TABLE_NAMES)
