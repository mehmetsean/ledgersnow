import csv
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgersnow import semi
from ledgersnow.migrate import apply, load_migrations
from ledgersnow.schema import columns
from ledgersnow.semi import (
    SemiError,
    accounts_json,
    flatten_accounts,
    load_accounts_json,
    parse_accounts,
)

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime.fromtimestamp(1_764_000_000, tz=UTC)
NAMES = columns("chart_of_accounts")
Row = tuple[str | None, ...]


@pytest.fixture
def conn() -> Iterator[duckdb.DuckDBPyConnection]:
    connection = duckdb.connect()
    apply(connection, load_migrations(ROOT / "sql" / "migrations"))
    yield connection
    connection.close()


def doc(*rows: Row) -> str:
    return json.dumps([dict(zip(NAMES, r, strict=True)) for r in rows])


def csv_rows(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader)
        return [tuple(v if v != "" else None for v in r) for r in reader]


def test_synthbiz_accounts_flatten_to_the_csv_rows(
    conn: duckdb.DuckDBPyConnection, source_dir: Path
) -> None:
    path = source_dir / "chart_of_accounts.csv"
    expected = sorted(csv_rows(path), key=lambda r: str(r[0]))
    assert len(expected) > 0
    text = accounts_json(path)
    assert load_accounts_json(conn, text, name="coa.json", now=NOW) == len(expected)
    assert flatten_accounts(conn) == expected


def test_accounts_json_is_the_same_on_every_call(source_dir: Path) -> None:
    path = source_dir / "chart_of_accounts.csv"
    assert accounts_json(path) == accounts_json(path)
    first = json.loads(accounts_json(path))[0]
    assert list(first) == NAMES


def test_hand_written_document_with_null(conn: duckdb.DuckDBPyConnection) -> None:
    text = doc(
        ("2", "Cash", "asset", "debit", None), ("1", "Fees", "expense", "debit", "x")
    )
    assert load_accounts_json(conn, text, name="a.json", now=NOW) == 2
    assert flatten_accounts(conn) == [
        ("1", "Fees", "expense", "debit", "x"),
        ("2", "Cash", "asset", "debit", None),
    ]


def test_empty_array_gives_zero_rows(conn: duckdb.DuckDBPyConnection) -> None:
    assert load_accounts_json(conn, "[]", name="e.json", now=NOW) == 0
    count = conn.execute("SELECT count(*) FROM RAW.chart_of_accounts_json").fetchone()
    assert count == (1,)
    assert flatten_accounts(conn) == []


def test_two_files_give_both_sets_of_rows(conn: duckdb.DuckDBPyConnection) -> None:
    one = doc(("1", "A", "asset", "debit", None))
    two = doc(("2", "B", "asset", "debit", None), ("3", "C", "asset", "debit", None))
    load_accounts_json(conn, one, name="one.json", now=NOW)
    load_accounts_json(conn, two, name="two.json", now=NOW)
    assert [r[0] for r in flatten_accounts(conn)] == ["1", "2", "3"]
    files = conn.execute(
        "SELECT _file_name, count(*) FROM MART.chart_of_accounts_json_flat "
        "GROUP BY 1 ORDER BY 1"
    ).fetchall()
    assert files == [("one.json", 1), ("two.json", 2)]


def test_loaded_at_is_utc(conn: duckdb.DuckDBPyConnection) -> None:
    zone = timezone(timedelta(hours=3))
    load_accounts_json(conn, "[]", name="a.json", now=NOW.astimezone(zone))
    load_accounts_json(conn, "[]", name="b.json", now=NOW.replace(tzinfo=None))
    rows = conn.execute(
        "SELECT _file_name, _loaded_at FROM RAW.chart_of_accounts_json ORDER BY 1"
    ).fetchall()
    assert rows == [
        ("a.json", NOW.replace(tzinfo=None)),
        ("b.json", NOW.replace(tzinfo=None)),
    ]


def test_shipped_sql_uses_the_snowflake_functions() -> None:
    insert = (ROOT / "sql" / "load" / "insert_accounts_json.sql").read_text("utf-8")
    view = (ROOT / "sql" / "migrations" / "V010__chart_of_accounts_json.sql").read_text(
        "utf-8"
    )
    assert "PARSE_JSON(" in insert
    assert "LATERAL FLATTEN(" in view
    assert "doc VARIANT" in view


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "accounts JSON is not valid JSON"),
        ("", "accounts JSON is not valid JSON"),
        ("[1,", "accounts JSON is not valid JSON"),
        ("[NaN]", "accounts JSON has a value that is not plain JSON"),
        ("[Infinity]", "accounts JSON has a value that is not plain JSON"),
        (
            '[{"account_id": "1", "account_id": "2"}]',
            "accounts JSON has a duplicate key",
        ),
        ("{}", "accounts JSON must be an array of objects"),
        ('"x"', "accounts JSON must be an array of objects"),
        ("[1]", f"accounts JSON item 0 must have the columns of {semi.TABLE}"),
        ("[{}]", f"accounts JSON item 0 must have the columns of {semi.TABLE}"),
        ("\ud800", "accounts JSON is not valid UTF-8 text"),
        ("[" * 100000, "accounts JSON is not valid JSON"),
    ],
)
def test_bad_text_raises_a_named_error(
    conn: duckdb.DuckDBPyConnection, text: str, message: str
) -> None:
    with pytest.raises(SemiError, match=re.escape(message) + "$"):
        load_accounts_json(conn, text, name="x.json", now=NOW)
    count = conn.execute("SELECT count(*) FROM RAW.chart_of_accounts_json").fetchone()
    assert count == (0,)


def test_wrong_value_type_and_extra_column_are_refused() -> None:
    good = dict.fromkeys(NAMES, "x")
    with pytest.raises(
        SemiError,
        match=re.escape("accounts JSON item 1 column role must be text or null") + "$",
    ):
        parse_accounts(json.dumps([good, {**good, "role": 5}]))
    with pytest.raises(SemiError, match=re.escape("item 0 must have the columns")):
        parse_accounts(json.dumps([{**good, "extra": "x"}]))
    missing = {k: v for k, v in good.items() if k != "role"}
    with pytest.raises(SemiError, match=re.escape("item 0 must have the columns")):
        parse_accounts(json.dumps([missing]))


def test_key_order_does_not_matter() -> None:
    reordered = dict(reversed(list(dict.fromkeys(NAMES, "x").items())))
    assert parse_accounts(json.dumps([reordered])) == [dict.fromkeys(NAMES, "x")]


def test_size_limit_at_n_and_n_plus_one(monkeypatch: pytest.MonkeyPatch) -> None:
    text = doc(("1", "Cash", "asset", "debit", None))
    monkeypatch.setattr(semi, "MAX_BYTES", len(text))
    assert len(parse_accounts(text)) == 1
    with pytest.raises(
        SemiError, match=re.escape(f"accounts JSON is larger than {len(text)} bytes")
    ):
        parse_accounts(text + " ")


def test_size_limit_counts_bytes_not_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = dict(zip(NAMES, ("1", "é", "a", "d", None), strict=True))
    text = json.dumps([item], ensure_ascii=False)
    assert len(text.encode("utf-8")) == len(text) + 1
    monkeypatch.setattr(semi, "MAX_BYTES", len(text))
    with pytest.raises(SemiError, match=re.escape("is larger than")):
        parse_accounts(text)


def test_insert_failure_is_a_named_error() -> None:
    bare = duckdb.connect()
    with pytest.raises(SemiError, match=re.escape("accounts JSON insert failed")):
        load_accounts_json(bare, "[]", name="x.json", now=NOW)


def write_csv(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8", newline="")
    return path


def test_accounts_json_turns_empty_field_into_null(tmp_path: Path) -> None:
    header = ",".join(NAMES)
    path = write_csv(tmp_path / "a.csv", f"{header}\n1,Cash,asset,debit,\n")
    assert json.loads(accounts_json(path)) == [
        {
            "account_id": "1",
            "account_name": "Cash",
            "account_type": "asset",
            "normal_balance": "debit",
            "role": None,
        }
    ]


def test_accounts_json_header_only_gives_empty_array(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "a.csv", ",".join(NAMES) + "\n")
    assert accounts_json(path) == "[]"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "accounts CSV header does not match chart_of_accounts"),
        ("a,b\n", "accounts CSV header does not match chart_of_accounts"),
        (",".join(NAMES) + "\n1,2\n", "accounts CSV row 1 has the wrong column count"),
    ],
)
def test_accounts_json_bad_csv(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(SemiError, match=re.escape(message) + "$"):
        accounts_json(write_csv(tmp_path / "a.csv", text))


def test_accounts_json_unreadable_files(tmp_path: Path) -> None:
    message = "accounts CSV cannot be read as UTF-8 CSV"
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(SemiError, match=re.escape(message) + "$"):
        accounts_json(bad)
    with pytest.raises(
        SemiError,
        match=re.escape("cannot read accounts CSV: No such file or directory") + "$",
    ):
        accounts_json(tmp_path / "none.csv")
    huge = write_csv(tmp_path / "huge.csv", "a" * 200_000 + "\n")
    with pytest.raises(SemiError, match=re.escape(message) + "$"):
        accounts_json(huge)


def test_accounts_json_refuses_a_link_and_a_big_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = write_csv(tmp_path / "a.csv", ",".join(NAMES) + "\n")
    (tmp_path / "link.csv").symlink_to(real)
    with pytest.raises(
        SemiError, match=re.escape("accounts CSV is not a regular file") + "$"
    ):
        accounts_json(tmp_path / "link.csv")
    monkeypatch.setattr(semi, "MAX_BYTES", 10)
    with pytest.raises(
        SemiError, match=re.escape("accounts CSV is larger than 10 bytes") + "$"
    ):
        accounts_json(real)


cell = st.one_of(st.none(), st.text(max_size=12))
account = st.tuples(st.text(min_size=1, max_size=8), cell, cell, cell, cell)


@settings(max_examples=60, deadline=None)
@given(st.lists(account, max_size=8, unique_by=lambda r: r[0]))
def test_round_trip_matches_plain_rows(rows: list[Row]) -> None:
    connection = duckdb.connect()
    apply(connection, load_migrations(ROOT / "sql" / "migrations"))
    text = doc(*rows)
    assert load_accounts_json(connection, text, name="p.json", now=NOW) == len(rows)
    assert flatten_accounts(connection) == sorted(rows, key=lambda r: str(r[0]))
    connection.close()


json_value = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=5),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.sampled_from(NAMES + ["x"]), inner, max_size=5)
    ),
    max_leaves=10,
)


@given(st.one_of(st.text(max_size=60), json_value.map(json.dumps)))
def test_parse_accounts_only_raises_the_named_error(text: str) -> None:
    try:
        found = parse_accounts(text)
    except SemiError:
        return
    assert isinstance(found, list)
