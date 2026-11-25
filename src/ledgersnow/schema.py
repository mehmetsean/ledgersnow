from collections.abc import Mapping
from dataclasses import dataclass

from synthbiz import schema as synthbiz_schema


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[str, ...]
    primary_key: tuple[str, ...]


def _load() -> dict[str, TableSpec]:
    tables = synthbiz_schema.schema_dict()["tables"]
    out = {}
    for name in synthbiz_schema.TABLE_NAMES:
        out[name] = TableSpec(
            name=name,
            columns=tuple(synthbiz_schema.columns(name)),
            primary_key=tuple(tables[name]["primary_key"]),
        )
    return out


TABLES: Mapping[str, TableSpec] = _load()


def columns(table: str) -> list[str]:
    if table not in TABLES:
        raise KeyError(f"unknown table: {table!r}")
    return list(TABLES[table].columns)
