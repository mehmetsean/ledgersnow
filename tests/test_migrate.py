import os
import re
import tempfile
from pathlib import Path

import duckdb
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from ledgersnow.migrate import (
    MAX_FILE_BYTES,
    Migration,
    MigrationError,
    apply,
    load_migrations,
)

SHA_OF_X = "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"


def put(folder: Path, name: str, sql: str = "SELECT 1;") -> None:
    (folder / name).write_text(sql, encoding="utf-8")


def mig(version: int, sql: str, name: str = "m") -> Migration:
    return Migration(version, name, sql, f"sum{version}{sql}")


def test_empty_folder_returns_empty_list(tmp_path: Path) -> None:
    assert load_migrations(tmp_path) == []


def test_files_load_in_version_order(tmp_path: Path) -> None:
    put(tmp_path, "V002__second.sql", "x")
    put(tmp_path, "V001__first.sql", "y")
    result = load_migrations(tmp_path)
    assert [(m.version, m.name, m.sql) for m in result] == [
        (1, "first", "y"),
        (2, "second", "x"),
    ]


def test_checksum_is_sha256_of_file_bytes(tmp_path: Path) -> None:
    put(tmp_path, "V001__a.sql", "x")
    assert load_migrations(tmp_path)[0].checksum == SHA_OF_X


def test_other_files_are_ignored(tmp_path: Path) -> None:
    put(tmp_path, "V001__a.sql")
    put(tmp_path, "README.md", "text")
    put(tmp_path, "V002__a.sql.bak", "text")
    assert [m.version for m in load_migrations(tmp_path)] == [1]


def test_gap_raises(tmp_path: Path) -> None:
    put(tmp_path, "V001__a.sql")
    put(tmp_path, "V003__c.sql")
    with pytest.raises(
        MigrationError, match=re.escape("migration version gap: expected 2")
    ):
        load_migrations(tmp_path)


def test_first_version_must_be_one(tmp_path: Path) -> None:
    put(tmp_path, "V002__a.sql")
    with pytest.raises(
        MigrationError, match=re.escape("migration version gap: expected 1")
    ):
        load_migrations(tmp_path)


def test_duplicate_version_raises(tmp_path: Path) -> None:
    put(tmp_path, "V001__a.sql")
    put(tmp_path, "V001__b.sql")
    with pytest.raises(
        MigrationError, match=re.escape("duplicate migration version: 1")
    ):
        load_migrations(tmp_path)


@pytest.mark.parametrize(
    "name",
    [
        "v001__a.sql",
        "V1__a.sql",
        "V001_a.sql",
        "V001__A.sql",
        "V001__.sql",
        "001__a.sql",
    ],
)
def test_bad_name_raises(tmp_path: Path, name: str) -> None:
    put(tmp_path, name)
    with pytest.raises(
        MigrationError, match=re.escape(f"bad migration file name: {name}")
    ):
        load_migrations(tmp_path)


def test_name_length_limit(tmp_path: Path) -> None:
    put(tmp_path, "V001__" + "a" * 60 + ".sql")
    assert load_migrations(tmp_path)[0].name == "a" * 60
    put(tmp_path, "V002__" + "a" * 61 + ".sql")
    with pytest.raises(
        MigrationError,
        match=re.escape("bad migration file name: V002__" + "a" * 61 + ".sql"),
    ):
        load_migrations(tmp_path)


def test_version_digit_limit(tmp_path: Path) -> None:
    put(tmp_path, "V0000001__a.sql")
    with pytest.raises(
        MigrationError, match=re.escape("bad migration file name: V0000001__a.sql")
    ):
        load_migrations(tmp_path)


def test_six_digit_version_is_a_gap_not_a_bad_name(tmp_path: Path) -> None:
    put(tmp_path, "V000001__a.sql")
    assert [m.version for m in load_migrations(tmp_path)] == [1]


def test_bad_name_message_is_escaped_and_cut(tmp_path: Path) -> None:
    name = "x\u202e\n" + "y" * 200 + ".sql"
    put(tmp_path, name)
    with pytest.raises(MigrationError) as info:
        load_migrations(tmp_path)
    message = str(info.value)
    assert message.startswith("bad migration file name: x\\u202e\\n")
    assert "\n" not in message
    assert len(message) == len("bad migration file name: ") + 80


def test_not_utf8_raises(tmp_path: Path) -> None:
    (tmp_path / "V001__a.sql").write_bytes(b"\xff\xfe")
    with pytest.raises(
        MigrationError, match=re.escape("migration file is not UTF-8: V001__a.sql")
    ):
        load_migrations(tmp_path)


def test_directory_with_sql_name_raises(tmp_path: Path) -> None:
    (tmp_path / "V001__a.sql").mkdir()
    with pytest.raises(
        MigrationError,
        match=re.escape("migration file is not a regular file: V001__a.sql"),
    ):
        load_migrations(tmp_path)


def test_symlink_raises(tmp_path: Path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("SELECT 1", encoding="utf-8")
    os.symlink(target, tmp_path / "V001__a.sql")
    with pytest.raises(
        MigrationError,
        match=re.escape("migration file is not a regular file: V001__a.sql"),
    ):
        load_migrations(tmp_path)


def test_size_limit(tmp_path: Path) -> None:
    (tmp_path / "V001__a.sql").write_bytes(b" " * MAX_FILE_BYTES)
    assert len(load_migrations(tmp_path)) == 1
    (tmp_path / "V002__b.sql").write_bytes(b" " * (MAX_FILE_BYTES + 1))
    with pytest.raises(
        MigrationError, match=re.escape("migration file is too large: V002__b.sql")
    ):
        load_migrations(tmp_path)


def test_unreadable_file_raises(tmp_path: Path) -> None:
    path = tmp_path / "V001__a.sql"
    path.write_text("x", encoding="utf-8")
    path.chmod(0)
    try:
        if os.geteuid() != 0:
            with pytest.raises(
                MigrationError,
                match=re.escape(
                    "cannot read migration file V001__a.sql: Permission denied"
                ),
            ):
                load_migrations(tmp_path)
    finally:
        path.chmod(0o600)


def test_missing_folder_raises(tmp_path: Path) -> None:
    with pytest.raises(
        MigrationError,
        match=re.escape("cannot list migration folder: No such file or directory"),
    ):
        load_migrations(tmp_path / "none")


def test_file_instead_of_folder_raises(tmp_path: Path) -> None:
    path = tmp_path / "f"
    path.write_text("x", encoding="utf-8")
    with pytest.raises(
        MigrationError, match=re.escape("cannot list migration folder: Not a directory")
    ):
        load_migrations(path)


def test_apply_runs_once() -> None:
    conn = duckdb.connect()
    migrations = [
        mig(1, "CREATE TABLE a (x INTEGER); INSERT INTO a VALUES (1);"),
        mig(2, "CREATE TABLE b (y INTEGER);"),
    ]
    assert apply(conn, migrations) == [1, 2]
    assert apply(conn, migrations) == []
    assert conn.execute("SELECT count(*) FROM a").fetchone() == (1,)
    rows = conn.execute(
        "SELECT version, name, checksum FROM META.migrations ORDER BY 1"
    )
    assert rows.fetchall() == [
        (1, "m", "sum1" + migrations[0].sql),
        (2, "m", "sum2" + migrations[1].sql),
    ]


def test_apply_only_new_versions() -> None:
    conn = duckdb.connect()
    first = mig(1, "CREATE TABLE a (x INTEGER);")
    second = mig(2, "CREATE TABLE b (y INTEGER);")
    assert apply(conn, [first]) == [1]
    assert apply(conn, [first, second]) == [2]


def test_apply_empty_list() -> None:
    conn = duckdb.connect()
    assert apply(conn, []) == []
    assert conn.execute("SELECT count(*) FROM META.migrations").fetchone() == (0,)


def test_changed_checksum_raises_before_anything_runs() -> None:
    conn = duckdb.connect()
    apply(conn, [mig(1, "CREATE TABLE a (x INTEGER);")])
    changed = Migration(1, "m", "CREATE TABLE a (x INTEGER);", "other")
    with pytest.raises(
        MigrationError, match=re.escape("migration V001 changed after it was applied")
    ):
        apply(conn, [changed, mig(2, "CREATE TABLE b (y INTEGER);")])
    tables = conn.execute("SELECT table_name FROM information_schema.tables").fetchall()
    assert ("b",) not in tables


@pytest.mark.parametrize("versions", [[2, 1], [1, 1], [3, 3, 4]])
def test_apply_rejects_bad_order(versions: list[int]) -> None:
    conn = duckdb.connect()
    with pytest.raises(
        MigrationError,
        match=re.escape("migrations must have ascending, unique versions"),
    ):
        apply(conn, [mig(v, "SELECT 1;") for v in versions])


def test_failed_migration_rolls_back_and_keeps_earlier_ones() -> None:
    conn = duckdb.connect()
    good = mig(1, "CREATE TABLE a (x INTEGER);")
    bad = mig(2, "CREATE TABLE b (y INTEGER); INSERT INTO missing VALUES (1);")
    with pytest.raises(
        MigrationError, match=re.escape("migration V002 failed: Catalog Error")
    ):
        apply(conn, [good, bad])
    tables = conn.execute("SELECT table_name FROM information_schema.tables").fetchall()
    assert ("a",) in tables
    assert ("b",) not in tables
    assert conn.execute("SELECT version FROM META.migrations").fetchall() == [(1,)]
    assert apply(conn, [good, mig(2, "CREATE TABLE b (y INTEGER);")]) == [2]


def test_skipped_statements_are_recorded_but_not_run() -> None:
    conn = duckdb.connect()
    sql = "CREATE ROLE loader; CREATE TABLE a (x INTEGER);"
    assert apply(conn, [mig(1, sql)]) == [1]
    assert conn.execute("SELECT count(*) FROM a").fetchone() == (0,)


def test_apply_translates_snowflake_types() -> None:
    conn = duckdb.connect()
    sql = "CREATE TABLE a (x NUMBER(18,0), t TIMESTAMP_NTZ, PRIMARY KEY (x));"
    apply(conn, [mig(1, sql)])
    rows = conn.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_name = 'a' ORDER BY ordinal_position"
    ).fetchall()
    assert rows == [("x", "BIGINT"), ("t", "TIMESTAMP")]


def folder_example(names: list[str]) -> None:
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw)
        for name in names:
            try:
                (folder / name).write_text("SELECT 1;", encoding="utf-8")
            except OSError:
                assume(False)
        try:
            load_migrations(folder)
        except MigrationError:
            pass


file_names = st.one_of(
    st.text(max_size=30),
    st.builds(
        lambda digits, rest: f"V{digits}__{rest}.sql",
        st.text(alphabet="0123456789", max_size=8),
        st.text(alphabet="abcxyz_ 019-A", max_size=70),
    ),
).filter(lambda s: s not in ("", ".", "..") and "/" not in s and "\x00" not in s)


@settings(deadline=None)
@given(st.lists(file_names, max_size=4, unique=True))
def test_load_never_raises_other_than_migration_error(names: list[str]) -> None:
    folder_example(names)


@settings(deadline=None)
@given(st.permutations([1, 2, 3, 4, 5]), st.integers(min_value=1, max_value=5))
def test_any_creation_order_loads_sorted(order: list[int], count: int) -> None:
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw)
        for v in order[:count]:
            put(folder, f"V{v:03d}__m.sql")
        versions = sorted(order[:count])
        if versions == list(range(1, count + 1)):
            assert [m.version for m in load_migrations(folder)] == versions
        else:
            expected = next(i for i, v in enumerate(versions, start=1) if v != i)
            message = f"migration version gap: expected {expected}"
            with pytest.raises(MigrationError, match=re.escape(message)):
                load_migrations(folder)


def test_applied_version_missing_from_folder_raises() -> None:
    conn = duckdb.connect()
    apply(conn, [mig(1, "SELECT 1"), mig(2, "SELECT 2")])
    with pytest.raises(MigrationError, match=re.escape("V002 is missing")):
        apply(conn, [mig(1, "SELECT 1")])


def test_non_database_error_rolls_back_and_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = duckdb.connect()
    calls: list[str] = []

    def boom(statement: str) -> str | None:
        calls.append(statement)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return statement

    monkeypatch.setattr("ledgersnow.migrate.to_duckdb", boom)
    with pytest.raises(KeyboardInterrupt):
        apply(conn, [mig(1, "CREATE TABLE t (a INTEGER); SELECT 1;")])
    monkeypatch.undo()
    assert conn.execute("SELECT count(*) FROM META.migrations").fetchone() == (0,)
    with pytest.raises(duckdb.CatalogException):
        conn.execute("SELECT * FROM t")
    assert apply(conn, [mig(1, "CREATE TABLE t (a INTEGER)")]) == [1]


def test_read_error_raises_for_any_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(tmp_path, "V001__a.sql")

    def fail(path: Path, limit: int) -> bytes:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("ledgersnow.migrate.read_plain", fail)
    with pytest.raises(
        MigrationError,
        match=re.escape("cannot read migration file V001__a.sql: Permission denied"),
    ):
        load_migrations(tmp_path)
