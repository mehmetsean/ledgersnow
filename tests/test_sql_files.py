from pathlib import Path

import duckdb
import pytest
from synthbiz import schema as synthbiz_schema

from ledgersnow.dialect import SKIPPED, to_duckdb
from ledgersnow.migrate import apply, load_migrations
from ledgersnow.schema import TABLES
from ledgersnow.sqlcheck import check_file, kind_of, split_statements

ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT / "sql"
DUCKDB_TYPE = {"string": "VARCHAR", "integer": "BIGINT", "date": "DATE"}


@pytest.fixture()
def conn() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    apply(connection, load_migrations(SQL_DIR / "migrations"))
    return connection


def table_columns(
    conn: duckdb.DuckDBPyConnection, schema: str, table: str
) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position",
        [schema, table],
    ).fetchall()
    return [(str(a), str(b)) for a, b in rows]


def test_every_sql_file_passes_the_text_check() -> None:
    files = sorted(SQL_DIR.rglob("*.sql"))
    assert len(files) >= 5
    for path in files:
        assert check_file(path) == [], path.name


def test_every_migration_statement_runs_or_is_skipped() -> None:
    seen = 0
    for migration in load_migrations(SQL_DIR / "migrations"):
        for statement in split_statements(migration.sql):
            seen += 1
            assert to_duckdb(statement) is not None or kind_of(statement) in SKIPPED
    assert seen > 0


def test_migration_versions_and_names() -> None:
    result = load_migrations(SQL_DIR / "migrations")
    assert [(m.version, m.name) for m in result] == [
        (1, "schemas_and_raw"),
        (2, "core_tables"),
        (3, "stage_and_file_formats"),
        (4, "journal_lines_pipe"),
        (5, "streams"),
        (6, "star_schema"),
        (7, "dynamic_table"),
        (8, "task_graph"),
        (9, "reconcile_result"),
        (10, "chart_of_accounts_json"),
        (11, "security_mapping"),
    ]


def test_schemas_exist(conn: duckdb.DuckDBPyConnection) -> None:
    rows = conn.execute(
        "SELECT schema_name FROM information_schema.schemata "
        "WHERE schema_name IN ('RAW', 'CORE', 'MART', 'SECURITY', 'META') "
        "ORDER BY 1"
    ).fetchall()
    assert rows == [("CORE",), ("MART",), ("META",), ("RAW",), ("SECURITY",)]


def test_raw_tables_match_synthbiz(conn: duckdb.DuckDBPyConnection) -> None:
    tables = synthbiz_schema.schema_dict()["tables"]
    checked = 0
    for name, spec in TABLES.items():
        expected = [
            (c["name"], DUCKDB_TYPE[c["type"]]) for c in tables[name]["columns"]
        ]
        expected += [
            ("_batch_id", "VARCHAR"),
            ("_file_name", "VARCHAR"),
            ("_file_row_number", "BIGINT"),
            ("_loaded_at", "TIMESTAMP"),
        ]
        assert table_columns(conn, "RAW", name) == expected, name
        assert [c for c, _ in expected[:-4]] == list(spec.columns)
        checked += 1
    assert checked == 10


def test_core_tables_match_synthbiz(conn: duckdb.DuckDBPyConnection) -> None:
    tables = synthbiz_schema.schema_dict()["tables"]
    for name in ["chart_of_accounts", "journal_lines"]:
        expected = [
            (c["name"], DUCKDB_TYPE[c["type"]]) for c in tables[name]["columns"]
        ]
        expected += [("_batch_id", "VARCHAR"), ("_loaded_at", "TIMESTAMP")]
        assert table_columns(conn, "CORE", name) == expected, name


def test_core_has_only_two_tables(conn: duckdb.DuckDBPyConnection) -> None:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'CORE' ORDER BY 1"
    ).fetchall()
    assert rows == [("chart_of_accounts",), ("journal_lines",)]


def test_core_key_is_not_enforced_like_snowflake(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    for _ in range(2):
        conn.execute(
            "INSERT INTO CORE.journal_lines (line_id, debit_cents) VALUES ('L1', 5)"
        )
    assert conn.execute("SELECT count(*) FROM CORE.journal_lines").fetchone() == (2,)


def test_primary_keys_in_core_match_synthbiz() -> None:
    text = (SQL_DIR / "migrations" / "V002__core_tables.sql").read_text(
        encoding="utf-8"
    )
    for name in ["chart_of_accounts", "journal_lines"]:
        key = ", ".join(TABLES[name].primary_key)
        assert f"PRIMARY KEY ({key})" in text


def test_migrations_are_applied_once_and_recorded(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    migrations = load_migrations(SQL_DIR / "migrations")
    assert apply(conn, migrations) == []
    rows = conn.execute("SELECT version, name FROM META.migrations ORDER BY 1")
    assert [v for v, _ in rows.fetchall()] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]


def test_stream_ddl_names_and_kinds() -> None:
    text = (SQL_DIR / "migrations" / "V005__streams.sql").read_text(encoding="utf-8")
    statements = [s.upper() for s in split_statements(text)]
    assert len(statements) == 2
    assert (
        "RAW.JOURNAL_LINES_STREAM ON TABLE RAW.JOURNAL_LINES APPEND_ONLY = TRUE"
        in " ".join(statements[0].split())
    )
    assert "APPEND_ONLY" not in statements[1]
    assert "ON TABLE CORE.JOURNAL_LINES" in " ".join(statements[1].split())


def test_task_graph_file_has_root_with_stream_check_and_one_child() -> None:
    text = (SQL_DIR / "migrations" / "V008__task_graph.sql").read_text(encoding="utf-8")
    creates = [s for s in split_statements(text) if "CREATE TASK" in s]
    assert len(creates) == 2
    root = " ".join(creates[0].split())
    assert "SCHEDULE = '1 MINUTE'" in root
    assert "WHEN SYSTEM$STREAM_HAS_DATA('RAW.JOURNAL_LINES_STREAM')" in root
    assert "AFTER CORE.task_ledger_root" in " ".join(creates[1].split())
    assert "SCHEDULE" not in creates[1]


def test_merge_uses_the_dedup_rule_from_the_spec() -> None:
    rule = (
        "QUALIFY ROW_NUMBER() OVER ( PARTITION BY line_id "
        "ORDER BY _loaded_at DESC, _file_name DESC, _file_row_number DESC ) = 1"
    )
    text = (SQL_DIR / "migrations" / "V008__task_graph.sql").read_text(encoding="utf-8")
    assert rule in " ".join(text.split())
    spec = (ROOT / "docs" / "spec.md").read_text(encoding="utf-8")
    assert rule.replace("( ", "(").replace(" )", ")") in " ".join(spec.split())


def test_dynamic_table_ddl_clauses() -> None:
    text = (SQL_DIR / "migrations" / "V007__dynamic_table.sql").read_text(
        encoding="utf-8"
    )
    flat = " ".join(text.split())
    assert "TARGET_LAG = '1 minute'" in flat
    assert "REFRESH_MODE = INCREMENTAL" in flat
    assert "FROM CORE.journal_lines GROUP BY period, account_id" in flat


def test_merge_files_name_every_core_column() -> None:
    task = (SQL_DIR / "migrations" / "V008__task_graph.sql").read_text(encoding="utf-8")
    accounts = (SQL_DIR / "load" / "merge_chart_of_accounts.sql").read_text(
        encoding="utf-8"
    )
    for table, text in [("journal_lines", task), ("chart_of_accounts", accounts)]:
        for column in TABLES[table].columns:
            assert f"s.{column}" in text
            if column not in TABLES[table].primary_key:
                assert f"{column} = s.{column}" in text
