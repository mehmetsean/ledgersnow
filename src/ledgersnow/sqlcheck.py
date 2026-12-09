import logging
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from ledgersnow.credits import canonical_size, load_rates
from ledgersnow.plainfile import read_plain
from ledgersnow.release import MAX_OFFSET_SECONDS

logging.getLogger("sqlglot").setLevel(logging.ERROR)

MAX_FILE_BYTES = 1_000_000

Seg = tuple[str, str]
BARE_ROLES = frozenset({"ACCOUNTADMIN", "PUBLIC"})
SPECIAL_RE = re.compile(r"[;'\"/$-]")


@dataclass(frozen=True)
class Finding:
    file: str
    statement_no: int
    kind: str
    message: str


def _read_token(text: str, i: int) -> tuple[str, int, bool]:
    n = len(text)
    ch = text[i]
    two = text[i : i + 2]
    if ch == "'":
        j = i + 1
        while j < n:
            if text[j] == "\\":
                j += 2
            elif text[j] == "'":
                return "string", j + 1, True
            else:
                j += 1
        return "string", n, False
    if ch == '"':
        j = text.find('"', i + 1)
        if j < 0:
            return "ident", n, False
        return "ident", j + 1, True
    if two == "$$":
        j = text.find("$$", i + 2)
        if j < 0:
            return "dollar", n, False
        return "dollar", j + 2, True
    if two == "/*":
        j = text.find("*/", i + 2)
        if j < 0:
            return "comment", n, False
        return "comment", j + 2, True
    j = text.find("\n", i)
    if j < 0:
        return "comment", n, True
    return "comment", j, True


def _in_word(text: str, i: int) -> bool:
    return i > 0 and (text[i - 1].isalnum() or text[i - 1] in "_$")


def _starts_token(text: str, i: int) -> bool:
    ch = text[i]
    two = text[i : i + 2]
    if two == "$$":
        return not _in_word(text, i)
    return ch in "'\"" or two in ("/*", "--", "//")


def scan(text: str) -> tuple[list[list[Seg]], str | None]:
    statements: list[list[Seg]] = []
    current: list[Seg] = []
    code: list[str] = []
    open_kind: str | None = None
    i = 0
    n = len(text)

    def flush() -> None:
        if code:
            current.append(("code", "".join(code)))
            code.clear()

    while i < n:
        if text[i] == ";":
            flush()
            statements.append(current)
            current = []
            i += 1
        elif _starts_token(text, i):
            flush()
            kind, end, closed = _read_token(text, i)
            current.append((kind, text[i:end]))
            if not closed:
                open_kind = kind
            i = end
        else:
            m = SPECIAL_RE.search(text, i + 1)
            end = m.start() if m else n
            code.append(text[i:end])
            i = end
    flush()
    statements.append(current)
    return statements, open_kind


def _has_content(segs: Sequence[Seg]) -> bool:
    for kind, text in segs:
        if kind == "comment":
            continue
        if text.strip():
            return True
    return False


def split_statements(text: str) -> list[str]:
    statements, _ = scan(text)
    out = []
    for segs in statements:
        if _has_content(segs):
            out.append("".join(t for _, t in segs).strip())
    return out


EQUALS = re.compile(r"(?<![<>!=:])=(?![>=])")


def normalize(statement: str) -> str:
    statements, _ = scan(statement)
    parts = []
    for segs in statements:
        for kind, text in segs:
            parts.append(" " if kind == "comment" else text)
        parts.append(" ")
    text = " ".join("".join(parts).upper().split())
    return " ".join(EQUALS.sub(" = ", text).split())


NAME = r'(?:"[^"]+"|[A-Z0-9_$]+)(?:\.(?:"[^"]+"|[A-Z0-9_$]+)){0,2}'
OBJECTS = (
    "DYNAMIC TABLE|MASKING POLICY|ROW ACCESS POLICY|RESOURCE MONITOR|FILE FORMAT"
    "|STREAM|TASK|PIPE|WAREHOUSE|ROLE|STAGE|TABLE|VIEW|SCHEMA|DATABASE"
    "|PROCEDURE|FUNCTION|USER"
)
KIND_RE = re.compile(
    rf"(CREATE|ALTER|DROP) (?:OR REPLACE )?"
    rf"(?:(?:TRANSIENT|TEMPORARY|SECURE|LOCAL|GLOBAL|VOLATILE) )*({OBJECTS})\b"
)


def statement_kind(normalized: str) -> str:
    match = KIND_RE.match(normalized)
    if match:
        return f"{match.group(1)} {match.group(2)}"
    words = normalized.split(" ", 1)
    return words[0]


def ddl_body(statement: str) -> str | None:
    segments, _ = scan(statement)
    for segs in segments:
        for index, (kind, text) in enumerate(segs):
            if kind != "code":
                continue
            found = re.search(r"\bAS\b", text, re.IGNORECASE)
            if found:
                rest = text[found.end() :] + "".join(t for _, t in segs[index + 1 :])
                return rest.strip()
    return None


def _stream(t: str) -> list[str]:
    head = rf"CREATE (OR REPLACE )?STREAM (IF NOT EXISTS )?{NAME} "
    if re.match(head + rf"(ON (TABLE|VIEW|STAGE|EXTERNAL TABLE) |CLONE ){NAME}", t):
        return []
    return ["stream has no source object (expected ON TABLE name)"]


def _task(t: str) -> list[str]:
    out = []
    has_schedule = re.search(r"\bSCHEDULE = '", t) is not None
    has_after = re.search(rf"\bAFTER {NAME}", t) is not None
    if has_schedule and has_after:
        out.append("task has SCHEDULE and AFTER (only the root task has a schedule)")
    if not has_schedule and not has_after:
        out.append("task has neither SCHEDULE nor AFTER")
    if has_schedule and not has_after and " WHEN " not in t:
        out.append("root task has no WHEN condition")
    if " AS " not in t:
        out.append("task has no AS body")
    return out


def _task_body(statement: str) -> list[str]:
    body = ddl_body(statement)
    if body is None:
        return []
    try:
        sqlglot.parse_one(body, read="snowflake")
    except SqlglotError as err:
        first = str(err).splitlines()[0][:120]
        return [f"task body does not parse: {first}"]
    return []


MAX_TASKS = 1000
MAX_LINKS = 100
TASK_HEAD = rf"CREATE (?:OR REPLACE )?TASK (?:IF NOT EXISTS )?({NAME})\b"
AFTER_LIST = rf"\bAFTER ({NAME}(?:\s*,\s*{NAME})*)"
RESUME = rf"ALTER TASK (?:IF EXISTS )?({NAME}) RESUME\b"


def _find(components: dict[str, str], name: str) -> str:
    while components[name] != name:
        components[name] = components[components[name]]
        name = components[name]
    return name


def _cycle_members(parents: dict[str, list[str]]) -> list[str]:
    left = {name: len(found) for name, found in parents.items()}
    children: dict[str, list[str]] = {name: [] for name in parents}
    for name, found in parents.items():
        for parent in found:
            children[parent].append(name)
    ready = [name for name, n in left.items() if n == 0]
    while ready:
        name = ready.pop()
        for child in children[name]:
            left[child] -= 1
            if left[child] == 0:
                ready.append(child)
    return sorted(name for name, n in left.items() if n > 0)


def check_task_graph(statements: Sequence[str]) -> list[str]:
    parents: dict[str, list[str]] = {}
    resumed: list[str] = []
    out: list[str] = []
    for statement in statements:
        norm = normalize(statement)
        head = re.match(TASK_HEAD, norm)
        if head:
            name = head.group(1)
            after = re.search(AFTER_LIST, norm)
            if name in parents:
                out.append(f"task {name} is created twice")
            parents[name] = re.findall(NAME, after.group(1)) if after else []
            continue
        resume = re.fullmatch(RESUME, norm)
        if resume:
            resumed.append(resume.group(1))
    if not parents:
        return out
    if len(parents) > MAX_TASKS:
        out.append(f"task graph has more than {MAX_TASKS} tasks")
    children: dict[str, int] = {}
    for name, found in parents.items():
        if len(found) > MAX_LINKS:
            out.append(f"task {name} has more than {MAX_LINKS} predecessors")
        for parent in found:
            if parent not in parents:
                out.append(f"task {name} runs after {parent}, which is not created")
            children[parent] = children.get(parent, 0) + 1
    for name, count in sorted(children.items()):
        if count > MAX_LINKS:
            out.append(f"task {name} has more than {MAX_LINKS} child tasks")
    cycle = _cycle_members(
        {n: [p for p in found if p in parents] for n, found in parents.items()}
    )
    if cycle:
        out.append(f"task graph has a cycle through {', '.join(cycle)}")
    out.extend(_root_findings(parents))
    out.extend(_resume_findings(parents, resumed))
    return out


def _root_findings(parents: dict[str, list[str]]) -> list[str]:
    components = {name: name for name in parents}
    for name, found in parents.items():
        for parent in found:
            if parent in parents:
                components[_find(components, name)] = _find(components, parent)
    roots: dict[str, list[str]] = {}
    for name, found in parents.items():
        roots.setdefault(_find(components, name), [])
        if not found:
            roots[_find(components, name)].append(name)
    out = []
    for names in roots.values():
        if len(names) > 1:
            out.append(
                f"one task graph has several root tasks: {', '.join(sorted(names))}"
            )
    return out


def _resume_findings(parents: dict[str, list[str]], resumed: list[str]) -> list[str]:
    out = []
    order = {name: i for i, name in enumerate(resumed)}
    for name in sorted(parents):
        if name not in order:
            out.append(f"task {name} is never resumed (tasks are created suspended)")
    for name, found in sorted(parents.items()):
        for parent in found:
            if name in order and parent in order and order[parent] < order[name]:
                out.append(f"task {parent} is resumed before its child {name}")
    return out


FREQUENCIES = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY", "NEVER")
STAMP_RE = (
    r"'\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?(?: ?[A-Z_/+:0-9-]+)?'"
)
START_RE = rf"IMMEDIATELY|{STAMP_RE}"
VALUE = r"('[^']*'|\S+)"
ACTIONS = ("NOTIFY", "SUSPEND", "SUSPEND_IMMEDIATE")
UNIT_SECONDS = {"SECOND": 1, "MINUTE": 60, "HOUR": 3600, "DAY": 86400}


def _dynamic_table(t: str) -> list[str]:
    out = []
    lag = re.search(
        r"\bTARGET_LAG = (?:'(\d{1,9}) (SECOND|MINUTE|HOUR|DAY)S?'|(\S+))", t
    )
    if lag is None:
        out.append("dynamic table has no TARGET_LAG")
    elif lag.group(1) is not None:
        seconds = int(lag.group(1)) * UNIT_SECONDS[lag.group(2)]
        if seconds < 60:
            out.append("TARGET_LAG is below 60 seconds")
    elif lag.group(3) != "DOWNSTREAM":
        out.append("TARGET_LAG is not a lag string or DOWNSTREAM")
    if re.search(r"\bWAREHOUSE = \S", t) is None:
        out.append("dynamic table has no WAREHOUSE")
    if re.search(r"\bAS (SELECT|WITH|\()", t) is None:
        out.append("dynamic table has no AS query")
    return out


TYPE = r"([A-Z0-9_]+(?: ?\([0-9, ]*\))?)"
POLICY_HEAD = rf"CREATE (?:OR REPLACE )?(?:MASKING|ROW ACCESS) POLICY (?:IF NOT EXISTS )?{NAME} AS"


def _masking(t: str) -> list[str]:
    match = re.match(
        rf"{POLICY_HEAD} \( ?\w+ {TYPE}(?:, [^)]*)?\) RETURNS {TYPE} ->", t
    )
    if match is None:
        return ["masking policy header not recognized (AS (arg TYPE) RETURNS TYPE ->)"]
    if match.group(1).replace(" ", "") != match.group(2).replace(" ", ""):
        return ["masking policy return type differs from the first argument type"]
    return []


def _row_access(t: str) -> list[str]:
    if re.match(rf"{POLICY_HEAD} \(.*\) RETURNS BOOLEAN ->", t):
        return []
    return ["row access policy must have AS (args) RETURNS BOOLEAN ->"]


def _grant(t: str) -> list[str]:
    from ledgersnow.grants import GrantError, parse_grants

    try:
        grants = parse_grants(t)
    except GrantError as err:
        return [str(err).split(":")[0]]
    out = []
    for g in grants:
        if g.role in BARE_ROLES:
            out.append(f"grant target must not be {g.role}")
        if g.privilege == "ROLE" and g.object_name in BARE_ROLES:
            out.append(f"role {g.object_name} must not be granted")
    return out


def _pipe(t: str) -> list[str]:
    if re.search(r"\bAS COPY INTO \S", t):
        return []
    return ["pipe has no AS COPY INTO statement"]


def _resource_monitor(t: str) -> list[str]:
    out = []
    quota = re.search(r"\bCREDIT_QUOTA = (\S+)", t)
    if quota is None:
        out.append("resource monitor has no CREDIT_QUOTA")
    elif re.fullmatch(r"\d+(?:\.\d+)?", quota.group(1)) is None:
        out.append("CREDIT_QUOTA must be a plain number such as 10 or 2.5")
    elif float(quota.group(1)) <= 0:
        out.append("CREDIT_QUOTA must be above 0")
    if re.search(r"\bTRIGGERS ON \S+ PERCENT DO \w", t) is None:
        out.append("resource monitor has no trigger (ON n PERCENT DO action)")
    if re.search(r"\bDO \w+ ?,", t):
        out.append("triggers are not separated by commas")
    for percent in re.findall(r"\bON (\S+) PERCENT DO", t):
        if re.fullmatch(r"\d+(?:\.\d+)?", percent) is None or float(percent) <= 0:
            out.append(f"trigger percent must be a number above 0, got {percent[:20]}")
    for action in re.findall(r"\bDO (\w+)", t):
        if action not in ACTIONS:
            out.append(
                f"trigger action {action} is not NOTIFY, SUSPEND or SUSPEND_IMMEDIATE"
            )
    freq = re.search(r"\bFREQUENCY = (\S+)", t)
    if freq and freq.group(1) not in FREQUENCIES:
        out.append("FREQUENCY must be DAILY, WEEKLY, MONTHLY, YEARLY or NEVER")
    start = re.search(rf"\bSTART_TIMESTAMP = {VALUE}", t)
    if freq and freq.group(1) != "NEVER" and start is None:
        out.append("resource monitor has FREQUENCY but no START_TIMESTAMP")
    if start and re.fullmatch(START_RE, start.group(1)) is None:
        out.append("START_TIMESTAMP must be IMMEDIATELY or a quoted timestamp")
    end = re.search(rf"\bEND_TIMESTAMP = {VALUE}", t)
    if end and re.fullmatch(STAMP_RE, end.group(1)) is None:
        out.append("END_TIMESTAMP must be a quoted timestamp")
    return out


MAX_AUTO_SUSPEND = 86400
MAX_CLUSTERS = 300
SUSPEND_MSG = (
    f"AUTO_SUSPEND must be a whole number of seconds from 1 to {MAX_AUTO_SUSPEND} "
    "(0 and NULL never suspend)"
)


def _settings(t: str) -> list[str]:
    out = []
    size = re.search(r"\bWAREHOUSE_SIZE = (\S+)", t)
    if size and canonical_size(size.group(1)) not in load_rates()[0]:
        out.append(f"unknown WAREHOUSE_SIZE {size.group(1)[:30]}")
    suspend = re.search(r"\bAUTO_SUSPEND = (\S+)", t)
    if suspend:
        ok = re.fullmatch(r"[1-9]\d{0,9}", suspend.group(1)) is not None
        if not ok or int(suspend.group(1)) > MAX_AUTO_SUSPEND:
            out.append(SUSPEND_MSG)
    resume = re.search(r"\bAUTO_RESUME = (\S+)", t)
    if resume and resume.group(1) != "TRUE":
        out.append("AUTO_RESUME must be TRUE")
    clusters = re.search(r"\bMAX_CLUSTER_COUNT = (\S+)", t)
    if clusters:
        ok = re.fullmatch(r"[1-9]\d{0,9}", clusters.group(1)) is not None
        if not ok or int(clusters.group(1)) > MAX_CLUSTERS:
            out.append(
                f"MAX_CLUSTER_COUNT must be a whole number from 1 to {MAX_CLUSTERS}"
            )
    return out


def _create_warehouse(t: str) -> list[str]:
    out = _settings(t)
    if re.search(r"\bWAREHOUSE_SIZE = ", t) is None:
        out.append("warehouse has no WAREHOUSE_SIZE")
    if re.search(r"\bAUTO_SUSPEND = ", t) is None:
        out.append("warehouse has no AUTO_SUSPEND")
    if re.search(r"\bAUTO_RESUME = ", t) is None:
        out.append("warehouse has no AUTO_RESUME")
    initial = re.search(r"\bINITIALLY_SUSPENDED = (\S+)", t)
    if initial and initial.group(1) not in ("TRUE", "FALSE"):
        out.append("INITIALLY_SUSPENDED must be TRUE or FALSE")
    return out


def _alter_warehouse(t: str) -> list[str]:
    head = rf"ALTER WAREHOUSE (IF EXISTS )?{NAME} "
    if re.fullmatch(head + r"(SUSPEND|RESUME( IF SUSPENDED)?)", t):
        return []
    if re.match(head + r"SET \S", t) is None:
        return ["alter warehouse must be SET, SUSPEND or RESUME"]
    out = _settings(t)
    if re.search(r"\bINITIALLY_SUSPENDED\b", t):
        out.append("INITIALLY_SUSPENDED applies only to CREATE WAREHOUSE")
    return out


def _create_database(t: str) -> list[str]:
    if re.search(r"\b(AT|BEFORE) ?\(", t) is None:
        return []
    out = []
    if t.startswith("CREATE OR REPLACE "):
        out.append("a clone with a time travel clause must not use OR REPLACE")
    found = re.search(r"\b(AT|BEFORE) \( ?OFFSET => -(\d+) ?\)", t)
    if found is None:
        out.append("clone time travel clause must be OFFSET => -n")
    elif not 1 <= int(found.group(2)) <= MAX_OFFSET_SECONDS:
        out.append(f"clone offset must be from 1 to {MAX_OFFSET_SECONDS} seconds")
    return out


def _alter_database(t: str) -> list[str]:
    swap = re.fullmatch(
        rf"ALTER DATABASE (?:IF EXISTS )?({NAME}) SWAP WITH ({NAME})", t
    )
    if swap and swap.group(1) == swap.group(2):
        return ["a swap needs two different database names"]
    tail = rf"(SWAP WITH {NAME}|RENAME TO {NAME}|SET \S.*|UNSET \S.*)"
    if re.fullmatch(rf"ALTER DATABASE (IF EXISTS )?{NAME} {tail}", t):
        return []
    return ["alter database must be SWAP WITH, RENAME TO, SET or UNSET"]


def _role(t: str) -> list[str]:
    if re.fullmatch(rf"CREATE (OR REPLACE )?ROLE (IF NOT EXISTS )?{NAME}", t):
        return []
    return ["role statement must be CREATE ROLE name"]


def _alter_task(t: str) -> list[str]:
    tail = r"(RESUME|SUSPEND|REFRESH|(SET|UNSET|MODIFY|ADD|REMOVE) \S.*)"
    if re.fullmatch(rf"ALTER TASK (IF EXISTS )?{NAME} {tail}", t):
        return []
    return ["alter task must end in RESUME, SUSPEND, REFRESH or SET, UNSET, MODIFY"]


def _alter_table_policy(t: str) -> list[str]:
    masking = rf"MODIFY COLUMN {NAME} (SET|UNSET) MASKING POLICY( {NAME})?"
    rap_add = rf"ADD ROW ACCESS POLICY {NAME} ON \( ?{NAME}(, ?{NAME})* ?\)"
    rap_drop = rf"DROP ROW ACCESS POLICY {NAME}"
    if re.fullmatch(
        rf"ALTER TABLE (IF EXISTS )?{NAME} ({masking}|{rap_add}|{rap_drop})", t
    ):
        return []
    return ["alter table policy statement not recognized"]


def _python_routine(t: str) -> list[str]:
    out = []
    if re.search(r"\bRETURNS \S", t) is None:
        out.append("routine has no RETURNS")
    if re.search(r"\bLANGUAGE PYTHON\b", t) is None:
        out.append("routine must be LANGUAGE PYTHON")
    if re.search(r"\bRUNTIME_VERSION = '\d+\.\d+'", t) is None:
        out.append("routine has no RUNTIME_VERSION")
    if re.search(r"\bIMPORTS = \('@[^']+\.PY'\)", t) is None:
        out.append("routine needs IMPORTS of one stage file ending in .py")
    if re.search(r"\bHANDLER = '[A-Z0-9_]+\.[A-Z0-9_]+'", t) is None:
        out.append("routine HANDLER must be 'module.function'")
    if t.startswith(("CREATE PROCEDURE", "CREATE OR REPLACE PROCEDURE")):
        if re.search(r"\bPACKAGES = \([^)]*'SNOWFLAKE-SNOWPARK-PYTHON'", t) is None:
            out.append("procedure needs PACKAGES with snowflake-snowpark-python")
    return out


RULES: dict[str, Callable[[str], list[str]]] = {
    "CREATE STREAM": _stream,
    "CREATE TASK": _task,
    "CREATE DYNAMIC TABLE": _dynamic_table,
    "CREATE MASKING POLICY": _masking,
    "CREATE ROW ACCESS POLICY": _row_access,
    "CREATE PIPE": _pipe,
    "CREATE RESOURCE MONITOR": _resource_monitor,
    "CREATE WAREHOUSE": _create_warehouse,
    "ALTER WAREHOUSE": _alter_warehouse,
    "CREATE DATABASE": _create_database,
    "ALTER DATABASE": _alter_database,
    "CREATE ROLE": _role,
    "GRANT": _grant,
    "REVOKE": _grant,
    "ALTER TASK": _alter_task,
    "ALTER TABLE POLICY": _alter_table_policy,
    "CREATE PROCEDURE": _python_routine,
    "CREATE FUNCTION": _python_routine,
}


def kind_of(statement: str) -> str:
    norm = normalize(statement)
    kind = statement_kind(norm)
    if kind == "ALTER TABLE" and " POLICY " in norm:
        return "ALTER TABLE POLICY"
    return kind


CLONE_HEAD = (
    r"CREATE (?:OR REPLACE )?(?:(?:TRANSIENT|TEMPORARY) )?"
    rf"(?:{OBJECTS}) (?:IF NOT EXISTS )?({NAME}) CLONE ({NAME})\b"
)
TRAVEL_RE = re.compile(r"\b(AT|BEFORE) ?\( ?(OFFSET|TIMESTAMP|STATEMENT|STREAM) ?=>")
WRITE_KINDS = ("INSERT", "UPDATE", "DELETE", "MERGE", "COPY", "TRUNCATE")


def _time_travel(statement: str, kind: str) -> list[str]:
    segments, _ = scan(statement)
    code = " ".join(t for segs in segments for k, t in segs if k == "code")
    code = " ".join(code.upper().split())
    clone = re.match(CLONE_HEAD, code)
    out = []
    if clone and clone.group(1) == clone.group(2):
        out.append("a clone needs a name different from its source")
    if TRAVEL_RE.search(code) is None:
        return out
    is_clone = clone is not None
    if kind in WRITE_KINDS or (kind.startswith("CREATE") and not is_clone):
        out.append("AT or BEFORE clause in a statement that writes and is not a clone")
    return out


KNOWN_START = frozenset(
    "ALTER BEGIN CALL COMMENT COMMIT COPY CREATE DELETE DESC DESCRIBE DROP "
    "EXECUTE EXPLAIN GET GRANT INSERT LIST MERGE PUT REMOVE REVOKE ROLLBACK "
    "SELECT SET SHOW TRUNCATE UNDROP UNSET UPDATE USE WITH".split()
)


def check_statement(statement: str) -> list[tuple[str, str]]:
    norm = normalize(statement)
    first = norm.split(" ", 1)[0]
    if first not in KNOWN_START:
        return [(kind_of(statement), "statement does not start with a known keyword")]
    kind = kind_of(statement)
    found = [(kind, m) for m in _time_travel(statement, kind)]
    rule = RULES.get(kind)
    if rule is not None:
        found += [(kind, m) for m in rule(norm)]
        if kind == "CREATE TASK":
            found += [(kind, m) for m in _task_body(statement)]
        return found
    try:
        tree = sqlglot.parse_one(statement, read="snowflake")
    except SqlglotError as err:
        first = str(err).splitlines()[0][:120]
        return found + [(kind, f"parse error: {first}")]
    if isinstance(tree, exp.Command):
        return found + [
            (kind, "generic command in sqlglot and no rule covers this kind")
        ]
    return found


def check_text(text: str, file: str = "<text>") -> list[Finding]:
    _, open_kind = scan(text)
    statements = split_statements(text)
    out = []
    for number, statement in enumerate(statements, start=1):
        for kind, message in check_statement(statement):
            out.append(Finding(file, number, kind, message))
    for message in check_task_graph(statements):
        out.append(Finding(file, len(statements), "TASK GRAPH", message))
    if open_kind is not None:
        out.append(Finding(file, len(statements), "FILE", f"unterminated {open_kind}"))
    return out


def check_file(path: Path) -> list[Finding]:
    name = str(path)
    try:
        data = read_plain(path, MAX_FILE_BYTES)
    except OSError as err:
        return [Finding(name, 0, "FILE", f"cannot read file: {err.strerror}")]
    if data is None:
        return [Finding(name, 0, "FILE", "not a regular file")]
    if len(data) > MAX_FILE_BYTES:
        return [Finding(name, 0, "FILE", f"file is larger than {MAX_FILE_BYTES} bytes")]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return [Finding(name, 0, "FILE", "file is not valid UTF-8")]
    return check_text(text, name)


def find_sql_files(roots: Sequence[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if root.is_dir():
            files.extend(sorted(root.rglob("*.sql")))
        else:
            files.append(root)
    return files


def _show(text: str) -> str:
    return text.encode("unicode_escape").decode("ascii")


def main(argv: Sequence[str]) -> int:
    files = find_sql_files([Path(a) for a in argv])
    if not files:
        print("no sql files found")
        return 1
    count = 0
    for path in files:
        for f in check_file(path):
            print(f"{_show(f.file)}:{f.statement_no}: {f.kind}: {_show(f.message)}")
            count += 1
    if count:
        print(f"{count} finding(s) in {len(files)} file(s)")
        return 1
    print(f"sql text check ok: {len(files)} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
