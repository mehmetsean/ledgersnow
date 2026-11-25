import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from ledgersnow.sqlcheck import NAME, normalize, split_statements

MAX_BYTES = 1_000_000
OWNER = "SYSADMIN"
READERS = ("LEDGER_ANALYST", "LEDGER_VIEWER")
LOADERS = ("LEDGER_LOADER",)
WARE = "LEDGER_WH"
WRITES = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "TRUNCATE",
        "WRITE",
        "OWNERSHIP",
        "ALL PRIVILEGES",
        "MODIFY",
        "MANAGE GRANTS",
        "OPERATE",
        "CREATE",
        "APPLY",
    }
)
WRITE_STARTS = ("CREATE ", "APPLY ")
KINDS = "DYNAMIC TABLE|FILE FORMAT|TABLE|VIEW|SCHEMA|DATABASE|WAREHOUSE|STAGE|STREAM|TASK|PIPE"
PLURALS = "DYNAMIC TABLES|FILE FORMATS|TABLES|VIEWS|SCHEMAS|STAGES|STREAMS|TASKS|PIPES"
ROLE_RE = re.compile(rf"GRANT ROLE ({NAME}) TO ROLE ({NAME})")
OBJECT_RE = re.compile(
    rf"GRANT ([A-Z_ ,]+?) ON (.+?) TO ROLE ({NAME})"
    r"(?: WITH GRANT OPTION)?(?: (?:COPY|REVOKE) CURRENT GRANTS)?"
)
BULK_RE = re.compile(rf"(FUTURE|ALL) ({PLURALS}) IN (SCHEMA|DATABASE) ({NAME})")
ONE_RE = re.compile(rf"({KINDS}) ({NAME})")


class GrantError(ValueError):
    pass


@dataclass(frozen=True)
class Grant:
    privilege: str
    object_kind: str
    object_name: str
    role: str
    with_grant_option: bool = False


def is_write(privilege: str) -> bool:
    return privilege in WRITES or privilege.startswith(WRITE_STARTS)


def _show(text: str) -> str:
    return text.encode("unicode_escape").decode("ascii")[:80]


def _privilege(text: str) -> str:
    word = " ".join(text.split())
    if word in ("ALL", "ALL PRIVILEGES"):
        return "ALL PRIVILEGES"
    return word


def _one(statement: str) -> list[Grant]:
    norm = normalize(statement)
    shown = _show(norm)
    if '"' in norm:
        raise GrantError(f"quoted names are not supported: {shown}")
    if norm.startswith("REVOKE "):
        raise GrantError(f"REVOKE is not supported: {shown}")
    if not norm.startswith("GRANT "):
        return []
    role_grant = ROLE_RE.fullmatch(norm)
    if role_grant:
        return [Grant("ROLE", "ROLE", role_grant.group(1), role_grant.group(2))]
    found = OBJECT_RE.fullmatch(norm)
    if found is None:
        raise GrantError(f"grant form is not supported: {shown}")
    option = " WITH GRANT OPTION" in norm
    privileges = [_privilege(p) for p in found.group(1).split(",")]
    if any(p == "" for p in privileges):
        raise GrantError(f"empty privilege in: {shown}")
    scope = found.group(2)
    bulk = BULK_RE.fullmatch(scope)
    one = ONE_RE.fullmatch(scope)
    if bulk:
        kind = f"{bulk.group(1)} {bulk.group(2)} IN {bulk.group(3)}"
        name = bulk.group(4)
    elif one:
        kind, name = one.group(1), one.group(2)
    else:
        raise GrantError(f"grant object is not supported: {shown}")
    return [Grant(p, kind, name, found.group(3), option) for p in privileges]


def parse_grants(text: str) -> list[Grant]:
    if len(text.encode("utf-8", errors="replace")) > MAX_BYTES:
        raise GrantError(f"grant text is larger than {MAX_BYTES} bytes")
    out: list[Grant] = []
    for statement in split_statements(text):
        out.extend(_one(statement))
    return out


def schema_of(grant: Grant) -> str | None:
    parts = grant.object_name.split(".")
    kind = grant.object_kind
    if kind == "SCHEMA" or kind.endswith("IN SCHEMA"):
        return parts[-1]
    if kind in ("DATABASE", "WAREHOUSE", "ROLE") or kind.endswith("IN DATABASE"):
        return None
    if len(parts) >= 2:
        return parts[-2]
    return None


def touches_schema(grant: Grant, schema: str) -> bool:
    kind = grant.object_kind
    if kind in ("WAREHOUSE", "ROLE"):
        return False
    if kind == "DATABASE":
        return grant.privilege != "USAGE"
    if kind.endswith("IN DATABASE"):
        return True
    found = schema_of(grant)
    return found is None or found == schema


def _children(grants: Sequence[Grant]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for g in grants:
        if g.privilege == "ROLE":
            out.setdefault(g.role, set()).add(g.object_name)
    return out


def _below(children: dict[str, set[str]], role: str) -> set[str]:
    seen = {role}
    todo = [role]
    while todo:
        for child in children.get(todo.pop(), set()):
            if child not in seen:
                seen.add(child)
                todo.append(child)
    return seen


def _cycle_roles(children: dict[str, set[str]]) -> list[str]:
    return sorted(
        r for r in children if any(r in _below(children, c) for c in children[r])
    )


def _effective(
    grants: Sequence[Grant], children: dict[str, set[str]], role: str
) -> list[Grant]:
    roles = _below(children, role)
    return [g for g in grants if g.role in roles and g.privilege != "ROLE"]


def check_least_privilege(
    grants: Sequence[Grant],
    *,
    owner: str = OWNER,
    readers: Collection[str] = READERS,
    loaders: Collection[str] = LOADERS,
    warehouse: str = WARE,
) -> list[str]:
    out: list[str] = []
    for g in grants:
        where = f"{g.object_kind} {g.object_name}"
        if g.privilege == "OWNERSHIP" and g.role != owner:
            out.append(f"role {g.role} holds OWNERSHIP on {where}")
        if g.role == "PUBLIC":
            out.append(f"direct grant to PUBLIC: {g.privilege} on {where}")
        if g.privilege == "ALL PRIVILEGES":
            out.append(f"role {g.role} holds ALL PRIVILEGES on {where}")
        if g.with_grant_option and g.role != owner:
            out.append(
                f"role {g.role} holds {g.privilege} on {where} WITH GRANT OPTION"
            )
        if g.privilege == "ROLE" and g.object_name == "ACCOUNTADMIN":
            out.append(f"ACCOUNTADMIN is granted to role {g.role}")
    children = _children(grants)
    cycle = _cycle_roles(children)
    if cycle:
        out.append(f"role cycle through {', '.join(cycle)}")
    out.extend(_warehouse_findings(grants, children, owner, warehouse))
    for role in sorted(set(loaders)):
        for g in _effective(grants, children, role):
            if touches_schema(g, "MART"):
                out.append(f"loader role {role} has {g.privilege} on MART")
    for role in sorted(set(readers)):
        for g in _effective(grants, children, role):
            if is_write(g.privilege):
                out.append(f"reader role {role} has {g.privilege} on {g.object_name}")
    return sorted(set(out))


def _warehouse_findings(
    grants: Sequence[Grant],
    children: dict[str, set[str]],
    owner: str,
    warehouse: str,
) -> list[str]:
    inner = {c for parent, kids in children.items() if parent != owner for c in kids}
    roles = {g.role for g in grants} | {
        g.object_name for g in grants if g.privilege == "ROLE"
    }
    out = []
    for role in sorted(roles - inner - {owner}):
        have = _effective(grants, children, role)
        if not have:
            continue
        houses = {
            g.object_name
            for g in have
            if g.object_kind == "WAREHOUSE" and g.privilege == "USAGE"
        }
        if houses != {warehouse}:
            seen = ", ".join(sorted(houses)) or "none"
            out.append(f"role {role} has USAGE on {seen}, needs exactly {warehouse}")
    return out
