import re
import stat
from collections.abc import Sequence
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection as Connection

from ledgersnow.sqlcheck import kind_of, scan

MAX_BYTES = 1_000_000
ROLE_RE = re.compile(r"[A-Z][A-Z0-9_]{0,254}")
HEAD_RE = re.compile(
    r"\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:MASKING|ROW\s+ACCESS)\s+POLICY\s+"
    r"([A-Za-z_]\w*\.[A-Za-z_]\w*)\s+AS\s*\((.*?)\)\s*RETURNS\s+.+?->\s*(.+)",
    re.IGNORECASE | re.DOTALL,
)
POLICY_KINDS = ("CREATE MASKING POLICY", "CREATE ROW ACCESS POLICY")


class PolicyError(ValueError):
    pass


def _prepare(conn: Connection) -> None:
    conn.execute("CREATE SCHEMA IF NOT EXISTS META")
    conn.execute("CREATE TABLE IF NOT EXISTS META.session_roles (role_name VARCHAR)")


def _statements(text: str) -> list[str]:
    out = []
    for segs in scan(text)[0]:
        code = "".join(t for kind, t in segs if kind != "comment").strip()
        if code:
            out.append(code)
    return out


def _argument_names(text: str) -> list[str]:
    flat = re.sub(r"\([^)]*\)", "", text)
    names = [part.split()[0] for part in flat.split(",") if part.split()]
    if not names or any(re.fullmatch(r"\w+", n) is None for n in names):
        raise PolicyError("policy arguments cannot be read")
    return names


def _macro(statement: str) -> tuple[str, str]:
    found = HEAD_RE.fullmatch(statement)
    if found is None:
        raise PolicyError("policy header must be NAME AS (args) RETURNS TYPE -> body")
    name, args, body = found.group(1), found.group(2), found.group(3).strip()
    names = ", ".join(_argument_names(args))
    return name, f"CREATE OR REPLACE MACRO {name}({names}) AS {body}"


def install_macros(conn: Connection, policy_sql: Path) -> list[str]:
    try:
        info = policy_sql.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise PolicyError("policy file is not a regular file")
        with policy_sql.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise PolicyError(f"policy file is larger than {MAX_BYTES} bytes")
        text = data.decode("utf-8")
    except OSError as err:
        raise PolicyError(f"cannot read policy file: {err.strerror}") from err
    except UnicodeDecodeError as err:
        raise PolicyError("policy file is not valid UTF-8") from err
    statements = _statements(text)
    macros = [_macro(s) for s in statements if kind_of(s) in POLICY_KINDS]
    for s in statements:
        if kind_of(s) not in POLICY_KINDS + ("ALTER TABLE POLICY",):
            raise PolicyError(f"policy file has a statement of kind {kind_of(s)}")
    if not macros:
        raise PolicyError("policy file has no policy")
    _prepare(conn)
    conn.execute(
        "CREATE OR REPLACE MACRO IS_ROLE_IN_SESSION(r) AS "
        "EXISTS (SELECT 1 FROM META.session_roles WHERE role_name = upper(r))"
    )
    created = []
    for name, sql in macros:
        try:
            conn.execute(sql)
        except duckdb.Error as err:
            first = str(err).splitlines()[0][:120]
            raise PolicyError(f"policy {name} does not run on DuckDB: {first}") from err
        created.append(name)
    return created


def with_session_roles(conn: Connection, roles: Sequence[str]) -> None:
    clean = sorted(set(roles))
    for role in clean:
        if ROLE_RE.fullmatch(role) is None:
            raise PolicyError("session role must be upper case letters, digits, _")
    _prepare(conn)
    conn.execute("DELETE FROM META.session_roles")
    for role in clean:
        conn.execute("INSERT INTO META.session_roles VALUES (?)", [role])
