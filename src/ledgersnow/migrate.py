import hashlib
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection as Connection

from ledgersnow.dialect import to_duckdb
from ledgersnow.sqlcheck import split_statements

NAME_RE = re.compile(r"V(\d{3,6})__([a-z0-9_]{1,60})\.sql")
MAX_FILE_BYTES = 1_000_000


class MigrationError(ValueError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str
    checksum: str


def _show(text: str) -> str:
    return text.encode("unicode_escape").decode("ascii")[:80]


def _checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes:
    shown = _show(path.name)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise MigrationError(f"migration file is not a regular file: {shown}")
        if info.st_size > MAX_FILE_BYTES:
            raise MigrationError(f"migration file is too large: {shown}")
        return path.read_bytes()
    except OSError as err:
        raise MigrationError(
            f"cannot read migration file {shown}: {err.strerror}"
        ) from err


def load_migrations(folder: Path) -> list[Migration]:
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name)
    except OSError as err:
        raise MigrationError(f"cannot list migration folder: {err.strerror}") from err
    found: dict[int, Migration] = {}
    for path in entries:
        if not path.name.endswith(".sql"):
            continue
        match = NAME_RE.fullmatch(path.name)
        if match is None:
            raise MigrationError(f"bad migration file name: {_show(path.name)}")
        version = int(match.group(1))
        if version in found:
            raise MigrationError(f"duplicate migration version: {version}")
        data = _read(path)
        try:
            sql = data.decode("utf-8")
        except UnicodeDecodeError as err:
            raise MigrationError(
                f"migration file is not UTF-8: {_show(path.name)}"
            ) from err
        found[version] = Migration(version, match.group(2), sql, _checksum(data))
    result = [found[v] for v in sorted(found)]
    for expected, migration in enumerate(result, start=1):
        if migration.version != expected:
            raise MigrationError(f"migration version gap: expected {expected}")
    return result


def _ensure_meta(conn: Connection) -> None:
    conn.execute("CREATE SCHEMA IF NOT EXISTS META")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS META.migrations ("
        "version INTEGER PRIMARY KEY, name VARCHAR NOT NULL, "
        "checksum VARCHAR NOT NULL, applied_at TIMESTAMP NOT NULL)"
    )


def apply(conn: Connection, migrations: Sequence[Migration]) -> list[int]:
    versions = [m.version for m in migrations]
    if versions != sorted(set(versions)):
        raise MigrationError("migrations must have ascending, unique versions")
    _ensure_meta(conn)
    rows = conn.execute("SELECT version, checksum FROM META.migrations").fetchall()
    applied = {int(v): str(c) for v, c in rows}
    for version in sorted(set(applied) - set(versions)):
        raise MigrationError(
            f"applied migration V{version:03d} is missing from the folder"
        )
    for m in migrations:
        if m.version in applied and applied[m.version] != m.checksum:
            raise MigrationError(
                f"migration V{m.version:03d} changed after it was applied"
            )
    done = []
    for m in migrations:
        if m.version in applied:
            continue
        _run_one(conn, m)
        done.append(m.version)
    return done


def _run_one(conn: Connection, m: Migration) -> None:
    conn.execute("BEGIN")
    try:
        for statement in split_statements(m.sql):
            translated = to_duckdb(statement)
            if translated:
                conn.execute(translated)
        conn.execute(
            "INSERT INTO META.migrations VALUES (?, ?, ?, now()::TIMESTAMP)",
            [m.version, m.name, m.checksum],
        )
        conn.execute("COMMIT")
    except duckdb.Error as err:
        conn.execute("ROLLBACK")
        first = str(err).splitlines()[0]
        raise MigrationError(
            f"migration V{m.version:03d} failed: {_show(first)}"
        ) from err
    except BaseException:
        conn.execute("ROLLBACK")
        raise
