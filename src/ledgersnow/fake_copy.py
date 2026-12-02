import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection as Connection

from ledgersnow.plainfile import read_plain, write_plain
from ledgersnow.schema import TABLES

LOAD_WINDOW = timedelta(days=64)
MAX_FILE_BYTES = 50_000_000
STAGE_NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
FILE_FORMATS = {".csv": "LEDGER_CSV", ".parquet": "LEDGER_PARQUET"}


class CopyError(ValueError):
    pass


@dataclass(frozen=True)
class StagedFile:
    name: str
    path: Path
    checksum: str
    staged_at: datetime


@dataclass(frozen=True)
class LoadRecord:
    table: str
    file_name: str
    checksum: str
    loaded_at: datetime


@dataclass(frozen=True)
class CopyResult:
    files_loaded: int
    files_skipped: int
    files_uncertain: int
    rows_loaded: int


def _show(text: str) -> str:
    return text.encode("unicode_escape").decode("ascii")[:80]


def _utc(value: datetime) -> datetime:
    # naive is UTC
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


class FakeStage:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self._files: dict[str, StagedFile] = {}

    def put(
        self, source: Path, *, now: datetime, name: str | None = None
    ) -> StagedFile:
        target = name if name is not None else source.name
        if STAGE_NAME_RE.fullmatch(target) is None:
            raise CopyError(f"bad stage file name: {_show(target)}")
        if Path(target).suffix not in FILE_FORMATS:
            raise CopyError(f"no file format for stage file: {_show(target)}")
        data = _read_source(source)
        path = self.folder / target
        _write_plain(path, data)
        staged = StagedFile(target, path, hashlib.sha256(data).hexdigest(), _utc(now))
        self._files[target] = staged
        return staged

    def files(self) -> list[StagedFile]:
        return [self._files[name] for name in sorted(self._files)]


def _write_plain(path: Path, data: bytes) -> None:
    shown = _show(path.name)
    try:
        done = write_plain(path, data)
    except OSError as err:
        raise CopyError(f"cannot write stage file {shown}: {err.strerror}") from err
    if not done:
        raise CopyError(f"stage file is not a regular file: {shown}")


def _read_source(source: Path) -> bytes:
    shown = _show(source.name)
    try:
        data = read_plain(source, MAX_FILE_BYTES)
    except OSError as err:
        raise CopyError(f"cannot read source file {shown}: {err.strerror}") from err
    if data is None:
        raise CopyError(f"source is not a regular file: {shown}")
    if len(data) > MAX_FILE_BYTES:
        raise CopyError(f"source file is too large: {shown}")
    return data


def _ensure_history(conn: Connection) -> None:
    conn.execute("CREATE SCHEMA IF NOT EXISTS META")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS META.load_history ("
        "table_name VARCHAR NOT NULL, file_name VARCHAR NOT NULL, "
        "checksum VARCHAR NOT NULL, loaded_at TIMESTAMP NOT NULL)"
    )


def load_history(conn: Connection, table: str) -> list[LoadRecord]:
    _ensure_history(conn)
    rows = conn.execute(
        "SELECT table_name, file_name, checksum, loaded_at FROM META.load_history "
        "WHERE table_name = ? ORDER BY loaded_at, file_name",
        [table],
    ).fetchall()
    return [LoadRecord(str(t), str(f), str(c), a) for t, f, c, a in rows]


def _load_file(
    conn: Connection,
    table: str,
    staged: StagedFile,
    batch_id: str | None,
    when: datetime,
) -> int:
    columns = list(TABLES[table].columns)
    if staged.path.suffix == ".parquet":
        reader = "read_parquet(?)"
    else:
        reader = "read_csv(?, header = true, all_varchar = true)"
    found = [
        str(d[0])
        for d in conn.execute(
            f"SELECT * FROM {reader} LIMIT 0", [str(staged.path)]
        ).description
    ]
    if found != columns:
        raise CopyError(
            f"columns of {_show(staged.name)} do not match {table}: "
            f"expected {','.join(columns)}, found {_show(','.join(found))}"
        )
    names = ", ".join(columns)
    cursor = conn.execute(
        f"INSERT INTO RAW.{table} ({names}, _batch_id, _file_name, "
        f"_file_row_number, _loaded_at) "
        f"SELECT {names}, ?, ?, row_number() OVER (), ? FROM {reader}",
        [batch_id, staged.name, when, str(staged.path)],
    )
    row = cursor.fetchone()
    assert row is not None
    return int(row[0])


def copy_into(
    conn: Connection,
    table: str,
    stage: FakeStage,
    pattern: str,
    *,
    force: bool = False,
    load_uncertain: bool = False,
    now: datetime,
    batch_id: str | None = None,
) -> CopyResult:
    if table not in TABLES:
        raise CopyError(f"unknown table: {_show(table)}")
    try:
        regex = re.compile(pattern)
    except re.error as err:
        raise CopyError(f"bad pattern: {err.msg}") from err
    when = _utc(now)
    _ensure_history(conn)
    rows = conn.execute(
        "SELECT file_name, checksum FROM META.load_history "
        "WHERE table_name = ? AND loaded_at >= ?",
        [table, when - LOAD_WINDOW],
    ).fetchall()
    known = {(str(f), str(c)) for f, c in rows}
    plan = []
    skipped = 0
    uncertain = 0
    for staged in stage.files():
        if regex.fullmatch(staged.name) is None:
            continue
        if force:
            plan.append(staged)
        elif (staged.name, staged.checksum) in known:
            skipped += 1
        elif when - staged.staged_at > LOAD_WINDOW and not load_uncertain:
            uncertain += 1
        else:
            plan.append(staged)
    total = _run(conn, table, plan, batch_id, when)
    return CopyResult(len(plan), skipped, uncertain, total)


def _run(
    conn: Connection,
    table: str,
    plan: list[StagedFile],
    batch_id: str | None,
    when: datetime,
) -> int:
    total = 0
    current = ""
    try:
        conn.execute("BEGIN")
    except duckdb.TransactionException as err:
        raise CopyError(
            f"copy into {table} needs its own transaction: close the open one first"
        ) from err
    try:
        for staged in plan:
            current = staged.name
            total += _load_file(conn, table, staged, batch_id, when)
            conn.execute(
                "INSERT INTO META.load_history VALUES (?, ?, ?, ?)",
                [table, staged.name, staged.checksum, when],
            )
        conn.execute("COMMIT")
    except duckdb.Error as err:
        conn.execute("ROLLBACK")
        first = str(err).splitlines()[0]
        raise CopyError(
            f"copy into {table} failed on {_show(current)}: {_show(first)}"
        ) from err
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return total
