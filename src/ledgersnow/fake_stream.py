import re
from collections.abc import Sequence
from dataclasses import dataclass

from duckdb import DuckDBPyConnection as Connection

NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*")
WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ACTION = '"METADATA$ACTION"'
ISUPDATE = '"METADATA$ISUPDATE"'


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class StreamError(ValueError):
    pass


def state_table(source: str, append_only: bool) -> str:
    if NAME_RE.fullmatch(source) is None:
        raise StreamError(f"source must be schema.table, got {source!r}")
    schema, table = source.lower().split(".")
    kind = "append" if append_only else "standard"
    # length prefix
    return f"META.stream_{kind}_{len(schema)}_{schema}_{table}"


@dataclass(frozen=True)
class Change:
    action: str
    is_update: bool
    row: tuple[object, ...]


class FakeStream:
    def __init__(self, source: str, append_only: bool, key: Sequence[str] = ()) -> None:
        if NAME_RE.fullmatch(source) is None:
            raise StreamError(f"source must be schema.table, got {source!r}")
        for name in key:
            if WORD_RE.fullmatch(name) is None:
                raise StreamError(f"bad key column: {name!r}")
        if not append_only and not key:
            raise StreamError("a standard stream needs key columns")
        self.source = source
        self.append_only = append_only
        self.key = tuple(key)
        self._quoted_key = tuple(quote(k) for k in key)
        self._state = state_table(source, append_only)

    def _ensure(self, conn: Connection) -> None:
        conn.execute("CREATE SCHEMA IF NOT EXISTS META")
        if self.append_only:
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS {self._state} (consumed_rowid BIGINT)"
            )
            row = conn.execute(f"SELECT count(*) FROM {self._state}").fetchone()
            assert row is not None
            if row[0] == 0:
                conn.execute(f"INSERT INTO {self._state} VALUES (-1)")
        else:
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS {self._state} AS "
                f"SELECT * FROM {self.source} LIMIT 0"
            )

    def columns(self, conn: Connection) -> list[str]:
        schema, table = self.source.split(".")
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE upper(table_schema) = upper(?) AND upper(table_name) = upper(?) "
            "ORDER BY ordinal_position",
            [schema, table],
        ).fetchall()
        if not rows:
            raise StreamError(f"source table not found: {self.source}")
        return [str(r[0]) for r in rows]

    def _select(self, conn: Connection) -> str:
        self._ensure(conn)
        cols = [quote(c) for c in self.columns(conn)]
        if self.append_only:
            names = ", ".join(cols)
            return (
                f"SELECT {names}, 'INSERT' AS {ACTION}, FALSE AS {ISUPDATE} "
                f"FROM {self.source} "
                f"WHERE rowid > (SELECT max(consumed_rowid) FROM {self._state})"
            )
        return self._standard_select(cols)

    def _standard_select(self, cols: list[str]) -> str:
        keys = self._quoted_key
        cur = ", ".join(f"c.{c}" for c in cols)
        old = ", ".join(f"o.{c}" for c in cols)
        on = " AND ".join(f"c.{k} = o.{k}" for k in keys)
        first = keys[0]
        changed = " OR ".join(f"c.{c} IS DISTINCT FROM o.{c}" for c in cols)
        return (
            f"SELECT {cur}, 'INSERT' AS {ACTION}, o.{first} IS NOT NULL AS {ISUPDATE} "
            f"FROM {self.source} c LEFT JOIN {self._state} o ON {on} "
            f"WHERE o.{first} IS NULL OR {changed} "
            f"UNION ALL "
            f"SELECT {old}, 'DELETE' AS {ACTION}, c.{first} IS NOT NULL AS {ISUPDATE} "
            f"FROM {self._state} o LEFT JOIN {self.source} c ON {on} "
            f"WHERE c.{first} IS NULL OR {changed}"
        )

    def read(self, conn: Connection) -> list[Change]:
        rows = conn.execute(self._select(conn)).fetchall()
        width = len(rows[0]) - 2 if rows else 0
        return [
            Change(str(r[width]), bool(r[width + 1]), tuple(r[:width])) for r in rows
        ]

    def materialize(self, conn: Connection, target: str) -> int:
        if NAME_RE.fullmatch(target) is None:
            raise StreamError(f"target must be schema.table, got {target!r}")
        conn.execute(f"CREATE OR REPLACE TABLE {target} AS {self._select(conn)}")
        row = conn.execute(f"SELECT count(*) FROM {target}").fetchone()
        assert row is not None
        return int(row[0])

    def consume(self, conn: Connection) -> int:
        row = conn.execute(f"SELECT count(*) FROM ({self._select(conn)})").fetchone()
        assert row is not None
        self.advance(conn)
        return int(row[0])

    def advance(self, conn: Connection) -> None:
        self._ensure(conn)
        if self.append_only:
            row = conn.execute(f"SELECT max(rowid) FROM {self.source}").fetchone()
            assert row is not None
            if row[0] is not None:
                conn.execute(f"UPDATE {self._state} SET consumed_rowid = ?", [row[0]])
        else:
            conn.execute(f"DELETE FROM {self._state}")
            conn.execute(f"INSERT INTO {self._state} SELECT * FROM {self.source}")

    def reset(self, conn: Connection) -> None:
        conn.execute(f"DROP TABLE IF EXISTS {self._state}")
