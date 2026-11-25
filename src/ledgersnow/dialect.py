import re
from collections.abc import Callable, Mapping

from ledgersnow.sqlcheck import kind_of, scan

SKIPPED: Mapping[str, str] = {
    "CREATE STAGE": "stages are modeled in Python, not run in DuckDB",
    "CREATE FILE FORMAT": "file formats are modeled in Python, not run in DuckDB",
    "CREATE PIPE": "pipes have no local equivalent",
    "CREATE STREAM": "streams have no local equivalent, a Python model is used",
    "CREATE TASK": "tasks have no local equivalent",
    "ALTER TASK": "tasks have no local equivalent",
    "CREATE DYNAMIC TABLE": "refresh behavior has no local equivalent",
    "CREATE MASKING POLICY": "policies run as macros, not as policy objects",
    "CREATE ROW ACCESS POLICY": "policies run as macros, not as policy objects",
    "ALTER TABLE POLICY": "policy attachment has no local equivalent",
    "CREATE RESOURCE MONITOR": "resource monitors have no local equivalent",
    "CREATE WAREHOUSE": "warehouses have no local equivalent",
    "CREATE ROLE": "roles are not run locally",
    "GRANT": "grants are not run locally",
    "REVOKE": "grants are not run locally",
    "USE": "session context is not modeled",
    "UNDROP": "DuckDB has no UNDROP",
}


def _number(match: re.Match[str]) -> str:
    precision = int(match.group(1))
    if precision <= 18:
        return "BIGINT"
    return f"DECIMAL({precision},0)"


Rewrite = Callable[[re.Match[str]], str] | str

REWRITES: Mapping[str, tuple[str, Rewrite]] = {
    "number_integer": (r"\bNUMBER\s*\(\s*(\d{1,2})\s*,\s*0\s*\)", _number),
    "number_scaled": (
        r"\bNUMBER\s*\(\s*(\d{1,2})\s*,\s*(\d{1,2})\s*\)",
        r"DECIMAL(\1,\2)",
    ),
    "timestamp_ntz": (r"\bTIMESTAMP_NTZ(?:\s*\(\s*\d\s*\))?", "TIMESTAMP"),
    "primary_key": (
        r",\s*(?:CONSTRAINT\s+\w+\s+)?PRIMARY\s+KEY\s*\([^)]*\)",
        "",
    ),
    "cluster_by": (r"\s+CLUSTER\s+BY\s*\([^)]*\)", ""),
}


def to_duckdb(statement: str) -> str | None:
    if kind_of(statement) in SKIPPED:
        return None
    segments, _ = scan(statement)
    parts = []
    for segs in segments:
        out = []
        for seg_kind, text in segs:
            if seg_kind == "code":
                for pattern, replacement in REWRITES.values():
                    text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
            out.append(text)
        parts.append("".join(out))
    return ";".join(parts).strip()
