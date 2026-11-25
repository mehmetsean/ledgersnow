import re
from collections.abc import Callable, Mapping, Sequence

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
    "CREATE PROCEDURE": "Snowpark routines are tested through local testing mode",
    "CREATE FUNCTION": "Snowpark routines are tested through local testing mode",
    "USE": "session context is not modeled",
    "UNDROP": "DuckDB has no UNDROP",
}


class DialectError(ValueError):
    pass


PATH_START = r"(?<![:\w.])\w+(?:\.\w+)*:"
UNSUPPORTED_PATH = re.compile(rf"{PATH_START}[A-Za-z_]\w*\s*(?:[.\[]|:(?!:))")
QUOTED_PATH = re.compile(rf"{PATH_START}$")


def _number(match: re.Match[str]) -> str:
    precision = int(match.group(1))
    if precision <= 18:
        return "BIGINT"
    return f"DECIMAL({precision},0)"


def _path(match: re.Match[str]) -> str:
    base, name, cast = match.group(1), match.group(2), match.group(3)
    if cast is None:
        return f"json_extract({base}, '$.{name}')"
    return f"CAST(json_extract_string({base}, '$.{name}') AS {cast})"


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
    "flatten": (
        r"\bLATERAL\s+FLATTEN\s*\(\s*INPUT\s*=>\s*(\w+\.\w+)\s*\)\s*(?:AS\s+)?(\w+)",
        r"LATERAL (SELECT UNNEST(CAST(\1 AS JSON[])) AS value) \2",
    ),
    "path": (
        r"(?<![:\w.])(\w+(?:\.\w+)*):([A-Za-z_]\w*)"
        r"(?:::([A-Za-z_]\w*(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?))?",
        _path,
    ),
    "parse_json": (r"\bPARSE_JSON\s*\(", "json("),
    "variant": (r"\bVARIANT\b", "JSON"),
}


def _refuse_paths(text: str, rest: Sequence[tuple[str, str]]) -> None:
    if UNSUPPORTED_PATH.search(text):
        raise DialectError("nested or indexed VARIANT path is not supported")
    if QUOTED_PATH.search(text) and rest and rest[0][1].startswith('"'):
        raise DialectError("quoted VARIANT path is not supported")


def to_duckdb(statement: str) -> str | None:
    if kind_of(statement) in SKIPPED:
        return None
    segments, _ = scan(statement)
    parts = []
    for segs in segments:
        out = []
        for index, (seg_kind, text) in enumerate(segs):
            if seg_kind == "code":
                _refuse_paths(text, segs[index + 1 :])
                for pattern, replacement in REWRITES.values():
                    text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
                if re.search(r"\bFLATTEN\b", text, re.IGNORECASE):
                    raise DialectError("FLATTEN form is not supported")
            out.append(text)
        parts.append("".join(out))
    return ";".join(parts).strip()
