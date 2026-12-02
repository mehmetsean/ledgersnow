import re
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection as Connection

from ledgersnow.dialect import to_duckdb
from ledgersnow.fake_copy import FakeStage, copy_into
from ledgersnow.fake_stream import FakeStream
from ledgersnow.plainfile import replace_into
from ledgersnow.resources import data_dir
from ledgersnow.sqlcheck import ddl_body, normalize, split_statements

SQL_DIR = data_dir() / "sql"
STREAM_TABLE = "RAW.journal_lines_stream"
DT_NAME = "MART.dt_trial_balance_monthly"
SNAPSHOT = "MART.trial_balance_snapshot"
PERIOD_RE = re.compile(r"\d{4}-\d{2}")
TASK_HEAD = re.compile(r"CREATE (?:OR REPLACE )?TASK (?:IF NOT EXISTS )?(\S+)")


class WarehouseError(ValueError):
    pass


@dataclass(frozen=True)
class Batch:
    table: str
    path: Path
    name: str
    batch_id: str
    stage: FakeStage
    now: datetime
    force: bool = False


@dataclass(frozen=True)
class BatchResult:
    batch_id: str
    files_loaded: int
    files_skipped: int
    rows_loaded: int


def load_batch(conn: Connection, batch: Batch) -> BatchResult:
    batch.stage.put(batch.path, now=batch.now, name=batch.name)
    result = copy_into(
        conn,
        batch.table,
        batch.stage,
        re.escape(batch.name),
        force=batch.force,
        now=batch.now,
        batch_id=batch.batch_id,
    )
    return BatchResult(
        batch.batch_id, result.files_loaded, result.files_skipped, result.rows_loaded
    )


def copy_to(
    conn: Connection, query: str, params: list[object], options: str, temp: Path
) -> None:
    conn.execute(f"COPY ({query}) TO '{temp}' ({options})", params)


def split_journal_lines(source: Path, out: Path) -> list[Path]:
    if "'" in str(out):
        raise WarehouseError("output folder name must not contain a quote")
    out.mkdir(parents=True, exist_ok=True)
    reader = "read_csv(?, header = true, all_varchar = true)"
    conn = duckdb.connect()
    periods = conn.execute(
        f"SELECT DISTINCT period FROM {reader} ORDER BY 1", [str(source)]
    ).fetchall()
    files = []
    for (period,) in periods:
        if PERIOD_RE.fullmatch(str(period)) is None:
            raise WarehouseError(f"bad period value: {str(period)[:20]!r}")
        target = out / f"journal_lines_{period}.csv"
        query = f"SELECT * FROM {reader} WHERE period = ?"
        write = partial(
            copy_to, conn, query, [str(source), period], "HEADER, FORMAT CSV"
        )
        try:
            replace_into(target, write)
        except OSError as err:
            raise WarehouseError(f"cannot write {target.name}: {err.strerror}") from err
        files.append(target)
    conn.close()
    return files


def _task_sql(name: str) -> str:
    text = (SQL_DIR / "migrations" / "V008__task_graph.sql").read_text("utf-8")
    for statement in split_statements(text):
        found = TASK_HEAD.match(normalize(statement))
        if found and found.group(1) == name.upper():
            body = ddl_body(statement)
            assert body is not None
            return body
    raise WarehouseError(f"task not found: {name}")


def _run_merge(conn: Connection, sql: str) -> int:
    run = to_duckdb(sql)
    assert run is not None
    row = conn.execute(run).fetchone()
    assert row is not None
    return int(row[0])


def _begin(conn: Connection, what: str) -> None:
    try:
        conn.execute("BEGIN")
    except duckdb.TransactionException as err:
        raise WarehouseError(f"{what} needs its own transaction") from err


def merge_core(conn: Connection, stream: FakeStream) -> int:
    if stream.source != "RAW.journal_lines" or not stream.append_only:
        raise WarehouseError(
            "merge_core needs an append-only stream on RAW.journal_lines"
        )
    sql = _task_sql("CORE.task_merge_journal_lines")
    _begin(conn, "merge into CORE")
    try:
        stream.materialize(conn, STREAM_TABLE)
        conn.execute("CREATE TABLE IF NOT EXISTS META.dirty_periods (period VARCHAR)")
        conn.execute(
            "INSERT INTO META.dirty_periods "
            f"SELECT DISTINCT period FROM {STREAM_TABLE} "
            "UNION SELECT DISTINCT period FROM CORE.journal_lines "
            f"WHERE line_id IN (SELECT line_id FROM {STREAM_TABLE})"
        )
        merged = _run_merge(conn, sql)
        stream.advance(conn)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return merged


def merge_accounts(conn: Connection) -> int:
    text = (SQL_DIR / "load" / "merge_chart_of_accounts.sql").read_text("utf-8")
    return _run_merge(conn, split_statements(text)[0])


def _dt_body() -> str:
    text = (SQL_DIR / "migrations" / "V007__dynamic_table.sql").read_text("utf-8")
    body = ddl_body(split_statements(text)[0])
    assert body is not None
    return body


def build_mart(conn: Connection, *, full: bool = False) -> None:
    conn.execute(f"CREATE OR REPLACE VIEW {DT_NAME} AS {_dt_body()}")
    conn.execute("CREATE TABLE IF NOT EXISTS META.dirty_periods (period VARCHAR)")
    exists = conn.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = 'MART' AND table_name = 'trial_balance_snapshot'"
    ).fetchone()
    assert exists is not None
    _begin(conn, "build_mart")
    try:
        if full or exists[0] == 0:
            conn.execute(
                f"CREATE OR REPLACE TABLE {SNAPSHOT} AS SELECT * FROM {DT_NAME}"
            )
        else:
            dirty = "(SELECT DISTINCT period FROM META.dirty_periods)"
            conn.execute(f"DELETE FROM {SNAPSHOT} WHERE period IN {dirty}")
            conn.execute(
                f"INSERT INTO {SNAPSHOT} SELECT * FROM {DT_NAME} WHERE period IN {dirty}"
            )
        conn.execute("DELETE FROM META.dirty_periods")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
