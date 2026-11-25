import re

from sqlglot.dialects.snowflake import Snowflake

NAME_RE = re.compile(r"[A-Z_][A-Z0-9_]{0,59}")
MAX_OFFSET_SECONDS = 86400
KEYWORDS = frozenset(Snowflake.Tokenizer.KEYWORDS)
TABLE = "CORE.JOURNAL_LINES"


class ReleaseError(ValueError):
    pass


def _show(value: object) -> str:
    return ascii(value)[:40]


def check_name(value: object, label: str) -> str:
    if not isinstance(value, str) or NAME_RE.fullmatch(value) is None:
        raise ReleaseError(
            f"{label} must match [A-Z_][A-Z0-9_]{{0,59}}, got {_show(value)}"
        )
    if value in KEYWORDS:
        raise ReleaseError(f"{label} is a SQL keyword: {value}")
    return value


def check_offset(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReleaseError(f"offset must be a whole number, got {_show(value)}")
    if not 1 <= value <= MAX_OFFSET_SECONDS:
        raise ReleaseError(
            f"offset must be from 1 to {MAX_OFFSET_SECONDS} seconds, got {value}"
        )
    return value


def release_statements(
    db: str, *, at_offset_seconds: int | None, clone_name: str
) -> list[str]:
    db = check_name(db, "database name")
    clone = check_name(clone_name, "clone name")
    if clone == db:
        raise ReleaseError("clone name must differ from the database name")
    clause = ""
    if at_offset_seconds is not None:
        clause = f" AT (OFFSET => -{check_offset(at_offset_seconds)})"
    return [
        f"CREATE DATABASE {clone} CLONE {db}{clause}",
        f"USE SCHEMA {clone}.INFORMATION_SCHEMA",
        "SELECT * FROM TABLE("
        f"POLICY_REFERENCES(REF_ENTITY_NAME => '{clone}.{TABLE}', "
        "REF_ENTITY_DOMAIN => 'TABLE'))",
    ]


def swap_statements(a: str, b: str) -> list[str]:
    a = check_name(a, "first database name")
    b = check_name(b, "second database name")
    if a == b:
        raise ReleaseError("a swap needs two different database names")
    return [f"ALTER DATABASE {a} SWAP WITH {b}"]
