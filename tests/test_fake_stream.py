import re

import duckdb
import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.fake_stream import Change, FakeStream, StreamError, state_table


@pytest.fixture()
def conn() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    connection.execute("CREATE SCHEMA RAW")
    connection.execute("CREATE TABLE RAW.t (k VARCHAR, v INTEGER)")
    return connection


def test_append_only_returns_inserts_once(conn: duckdb.DuckDBPyConnection) -> None:
    stream = FakeStream("RAW.t", True)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1), ('b', 2)")
    assert stream.read(conn) == [
        Change("INSERT", False, ("a", 1)),
        Change("INSERT", False, ("b", 2)),
    ]
    assert stream.read(conn) == stream.read(conn)
    assert stream.consume(conn) == 2
    assert stream.read(conn) == []
    assert stream.consume(conn) == 0


def test_consume_moves_the_offset_to_the_new_rows_only(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    stream = FakeStream("RAW.t", True)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1)")
    stream.consume(conn)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 9)")
    assert stream.read(conn) == [Change("INSERT", False, ("a", 9))]


def test_append_only_never_returns_a_delete(conn: duckdb.DuckDBPyConnection) -> None:
    stream = FakeStream("RAW.t", True)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1), ('b', 2), ('c', 3)")
    stream.consume(conn)
    conn.execute("DELETE FROM RAW.t WHERE k = 'b'")
    assert stream.read(conn) == []
    conn.execute("INSERT INTO RAW.t VALUES ('d', 4)")
    changes = stream.read(conn)
    assert changes == [Change("INSERT", False, ("d", 4))]
    assert {c.action for c in changes} == {"INSERT"}


def test_standard_stream_pairs_a_changed_row(conn: duckdb.DuckDBPyConnection) -> None:
    stream = FakeStream("RAW.t", False, key=["k"])
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1), ('b', 2)")
    assert stream.consume(conn) == 2
    conn.execute("UPDATE RAW.t SET v = 5 WHERE k = 'a'")
    changes = stream.read(conn)
    assert sorted(changes, key=lambda c: c.action) == [
        Change("DELETE", True, ("a", 1)),
        Change("INSERT", True, ("a", 5)),
    ]


def test_standard_stream_shows_plain_insert_and_delete(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    stream = FakeStream("RAW.t", False, key=["k"])
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1), ('b', 2)")
    stream.consume(conn)
    conn.execute("DELETE FROM RAW.t WHERE k = 'a'")
    conn.execute("INSERT INTO RAW.t VALUES ('c', 3)")
    changes = stream.read(conn)
    assert sorted(changes, key=lambda c: c.row) == [
        Change("DELETE", False, ("a", 1)),
        Change("INSERT", False, ("c", 3)),
    ]


def test_standard_stream_ignores_a_rewrite_with_the_same_values(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    stream = FakeStream("RAW.t", False, key=["k"])
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1)")
    stream.consume(conn)
    conn.execute("UPDATE RAW.t SET v = 1 WHERE k = 'a'")
    assert stream.read(conn) == []


def test_standard_stream_second_read_after_consume_is_empty(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    stream = FakeStream("RAW.t", False, key=["k"])
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1)")
    stream.consume(conn)
    conn.execute("UPDATE RAW.t SET v = 2")
    assert stream.consume(conn) == 2
    assert stream.read(conn) == []


def test_two_streams_on_one_table_keep_separate_offsets(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    first = FakeStream("RAW.t", True)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1)")
    first.consume(conn)
    second = FakeStream("RAW.t", False, key=["k"])
    assert second.read(conn) == [Change("INSERT", False, ("a", 1))]
    assert first.read(conn) == []


def test_reset_makes_every_row_pending_again(conn: duckdb.DuckDBPyConnection) -> None:
    stream = FakeStream("RAW.t", True)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1)")
    stream.consume(conn)
    stream.reset(conn)
    assert len(stream.read(conn)) == 1


def test_materialize_writes_the_snowflake_metadata_columns(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    stream = FakeStream("RAW.t", True)
    conn.execute("INSERT INTO RAW.t VALUES ('a', 1)")
    assert stream.materialize(conn, "RAW.t_stream") == 1
    row = conn.execute(
        'SELECT k, v, "METADATA$ACTION", "METADATA$ISUPDATE" FROM RAW.t_stream'
    ).fetchall()
    assert row == [("a", 1, "INSERT", False)]


@pytest.mark.parametrize(
    "args",
    [
        ("t", True, ()),
        ("RAW.t; DROP", True, ()),
        ("RAW.t", False, ()),
        ("RAW.t", False, ("k; x",)),
    ],
)
def test_bad_arguments_raise(args: tuple[str, bool, tuple[str, ...]]) -> None:
    with pytest.raises(StreamError):
        FakeStream(args[0], args[1], args[2])


def test_bad_materialize_target_and_missing_source(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    with pytest.raises(StreamError, match="target must be schema.table"):
        FakeStream("RAW.t", True).materialize(conn, "x y")
    with pytest.raises(StreamError, match="source table not found: RAW.nothing"):
        FakeStream("RAW.nothing", True).read(conn)


def test_odd_column_names_are_quoted() -> None:
    conn = duckdb.connect()
    conn.execute("CREATE SCHEMA RAW")
    conn.execute('CREATE TABLE RAW.q ("my col" VARCHAR, "select" INTEGER)')
    conn.execute("INSERT INTO RAW.q VALUES ('a', 1)")
    assert FakeStream("RAW.q", True).read(conn) == [Change("INSERT", False, ("a", 1))]
    stream = FakeStream("RAW.q", False, key=["select"])
    assert stream.read(conn) == [Change("INSERT", False, ("a", 1))]


WORDS = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,8}", fullmatch=True)


@given(WORDS, WORDS, WORDS, WORDS, st.booleans(), st.booleans())
def test_state_names_differ_for_different_sources(
    a: str, b: str, c: str, d: str, first: bool, second: bool
) -> None:
    left = (a.lower(), b.lower(), first)
    right = (c.lower(), d.lower(), second)
    same = state_table(f"{a}.{b}", first) == state_table(f"{c}.{d}", second)
    assert same == (left == right)


def test_streams_on_a_b_c_and_a_b_c_keep_their_own_state() -> None:
    connection = duckdb.connect()
    for schema, table in [("A_B", "C"), ("A", "B_C")]:
        connection.execute(f"CREATE SCHEMA {schema}")
        connection.execute(f"CREATE TABLE {schema}.{table} (k VARCHAR, v INTEGER)")
    one = FakeStream("A_B.C", True)
    two = FakeStream("A.B_C", True)
    connection.execute("INSERT INTO A_B.C VALUES ('a', 1), ('b', 2)")
    connection.execute("INSERT INTO A.B_C VALUES ('c', 3)")
    assert one.consume(connection) == 2
    assert two.read(connection) == [Change("INSERT", False, ("c", 3))]


@pytest.mark.parametrize("bad", ["a.b.c", "a", "a.", ".b", "a.b c"])
def test_state_table_refuses_a_bad_source(bad: str) -> None:
    with pytest.raises(
        StreamError, match=re.escape(f"source must be schema.table, got {bad!r}")
    ):
        state_table(bad, True)
