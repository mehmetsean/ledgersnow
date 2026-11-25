import re
import secrets
from dataclasses import dataclass

from ledgersnow.release import ReleaseError, check_name

PREFIX = "LEDGERSNOW_PROOF_"
TOKEN_RE = re.compile(r"[0-9A-F]{8}")
DEV_DATABASE = "LEDGERSNOW_DEV"
DEV_WAREHOUSE = "LEDGER_WH"
DEV_MONITOR = "LEDGER_MONITOR"
DEV_ROLES = (
    "LEDGER_RAW_WRITE",
    "LEDGER_CORE_WRITE",
    "LEDGER_CORE_READ",
    "LEDGER_MART_READ",
    "LEDGER_WH_USE",
    "LEDGER_LOADER",
    "LEDGER_ANALYST",
    "LEDGER_VIEWER",
)
ALL_DEV = (DEV_DATABASE, DEV_WAREHOUSE, DEV_MONITOR, *DEV_ROLES)


class NamesError(ValueError):
    pass


@dataclass(frozen=True)
class ProofNames:
    token: str
    database: str
    clone: str
    clone_past: str
    warehouse: str
    monitor: str
    run_role: str
    roles: tuple[tuple[str, str], ...]

    def role(self, dev_name: str) -> str:
        for dev, proof in self.roles:
            if dev == dev_name:
                return proof
        raise NamesError(f"unknown role name: {dev_name[:40]!r}")

    def every_name(self) -> list[str]:
        own = [self.database, self.clone, self.clone_past, self.warehouse]
        return own + [self.monitor, self.run_role] + [p for _, p in self.roles]


def new_token() -> str:
    return secrets.token_hex(4).upper()


def make_names(token: str) -> ProofNames:
    if not isinstance(token, str) or TOKEN_RE.fullmatch(token) is None:
        raise NamesError("token must be 8 upper case hex digits")
    base = f"{PREFIX}{token}"
    roles = tuple((dev, f"{base}_{dev.removeprefix('LEDGER_')}") for dev in DEV_ROLES)
    names = ProofNames(
        token=token,
        database=base,
        clone=f"{base}_CLONE",
        clone_past=f"{base}_PAST",
        warehouse=f"{base}_WH",
        monitor=f"{base}_MON",
        run_role=f"{base}_RUN",
        roles=roles,
    )
    try:
        for name in names.every_name():
            check_name(name, "proof name")
    except ReleaseError as err:
        raise NamesError(str(err)) from err
    return names


def mapping(names: ProofNames) -> dict[str, str]:
    out = {
        DEV_DATABASE: names.database,
        DEV_WAREHOUSE: names.warehouse,
        DEV_MONITOR: names.monitor,
    }
    out.update(dict(names.roles))
    return out


def rename(sql: str, names: ProofNames) -> str:
    table = mapping(names)
    words = sorted(table, key=len, reverse=True)
    pattern = re.compile(
        r"(?<![A-Za-z0-9_$])(" + "|".join(words) + r")(?![A-Za-z0-9_$])",
        re.IGNORECASE,
    )
    return pattern.sub(lambda m: table[m.group(1).upper()], sql)
