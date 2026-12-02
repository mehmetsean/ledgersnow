import csv
import io
import json
from datetime import datetime
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection as Connection

from ledgersnow.dialect import to_duckdb
from ledgersnow.fake_copy import _utc
from ledgersnow.plainfile import read_plain
from ledgersnow.schema import columns
from ledgersnow.warehouse import SQL_DIR

TABLE = "chart_of_accounts"
MAX_BYTES = 5_000_000
Account = dict[str, str | None]


class SemiError(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise SemiError("accounts JSON has a duplicate key")
    return dict(pairs)


def _no_constant(name: str) -> object:
    raise SemiError("accounts JSON has a value that is not plain JSON")


def accounts_json(source: Path) -> str:
    names = columns(TABLE)
    try:
        data = read_plain(source, MAX_BYTES)
    except OSError as err:
        raise SemiError(f"cannot read accounts CSV: {err.strerror}") from err
    if data is None:
        raise SemiError("accounts CSV is not a regular file")
    if len(data) > MAX_BYTES:
        raise SemiError(f"accounts CSV is larger than {MAX_BYTES} bytes")
    try:
        rows = list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))
    except (UnicodeDecodeError, csv.Error) as err:
        raise SemiError("accounts CSV cannot be read as UTF-8 CSV") from err
    if not rows or rows[0] != names:
        raise SemiError("accounts CSV header does not match chart_of_accounts")
    items: list[Account] = []
    for number, row in enumerate(rows[1:], start=1):
        if len(row) != len(names):
            raise SemiError(f"accounts CSV row {number} has the wrong column count")
        items.append(
            {n: (v if v != "" else None) for n, v in zip(names, row, strict=True)}
        )
    return json.dumps(items, ensure_ascii=True, separators=(",", ":"))


def parse_accounts(text: str) -> list[Account]:
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as err:
        raise SemiError("accounts JSON is not valid UTF-8 text") from err
    if size > MAX_BYTES:
        raise SemiError(f"accounts JSON is larger than {MAX_BYTES} bytes")
    try:
        found = json.loads(
            text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant
        )
    except SemiError:
        raise
    except (ValueError, RecursionError) as err:
        raise SemiError("accounts JSON is not valid JSON") from err
    if not isinstance(found, list):
        raise SemiError("accounts JSON must be an array of objects")
    names = columns(TABLE)
    for number, item in enumerate(found):
        if not isinstance(item, dict) or set(item) != set(names):
            raise SemiError(
                f"accounts JSON item {number} must have the columns of {TABLE}"
            )
        for name in names:
            if item[name] is not None and not isinstance(item[name], str):
                raise SemiError(
                    f"accounts JSON item {number} column {name} must be text or null"
                )
    return found


def load_accounts_json(conn: Connection, text: str, *, name: str, now: datetime) -> int:
    items = parse_accounts(text)
    sql = (SQL_DIR / "load" / "insert_accounts_json.sql").read_text("utf-8")
    run = to_duckdb(sql)
    assert run is not None
    try:
        conn.execute(run, [text, name, _utc(now)])
    except duckdb.Error as err:
        raise SemiError("accounts JSON insert failed") from err
    return len(items)


def flatten_accounts(conn: Connection) -> list[tuple[str | None, ...]]:
    names = ", ".join(columns(TABLE))
    rows = conn.execute(
        f"SELECT {names} FROM MART.chart_of_accounts_json_flat ORDER BY account_id"
    ).fetchall()
    return [tuple(r) for r in rows]
