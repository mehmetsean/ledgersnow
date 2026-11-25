import re
from pathlib import Path

from ledgersnow.credits import load_rates
from ledgersnow.grants import parse_grants
from ledgersnow.schema import columns
from ledgersnow.sqlcheck import check_file, normalize, split_statements

OPS = Path(__file__).resolve().parent.parent / "sql" / "ops"
SECURITY = Path(__file__).resolve().parent.parent / "sql" / "security"


def statements(name: str) -> list[str]:
    text = (OPS / name).read_text(encoding="utf-8")
    return [normalize(s) for s in split_statements(text)]


def test_every_ops_file_passes_the_text_check() -> None:
    files = sorted(OPS.glob("*.sql"))
    assert [f.name for f in files] == [
        "clustering.sql",
        "resource_monitor.sql",
        "warehouse.sql",
    ]
    for path in files:
        assert check_file(path) == [], path.name


def test_monitor_has_a_quota_and_the_three_triggers() -> None:
    [monitor] = statements("resource_monitor.sql")
    assert "CREDIT_QUOTA = 10 " in monitor
    triggers = re.findall(r"ON (\d+) PERCENT DO (\w+)", monitor)
    assert triggers == [
        ("75", "NOTIFY"),
        ("90", "SUSPEND"),
        ("100", "SUSPEND_IMMEDIATE"),
    ]
    assert "FREQUENCY = MONTHLY START_TIMESTAMP = IMMEDIATELY" in monitor


def test_warehouse_is_small_and_suspends_after_60_seconds() -> None:
    create, alter = statements("warehouse.sql")
    assert "WAREHOUSE_SIZE = XSMALL" in create
    assert "AUTO_SUSPEND = 60 " in create
    assert "AUTO_RESUME = TRUE" in create
    assert "INITIALLY_SUSPENDED = TRUE" in create
    assert alter == "ALTER WAREHOUSE LEDGER_WH SET RESOURCE_MONITOR = LEDGER_MONITOR"


def test_size_is_in_the_credit_table() -> None:
    rates, _ = load_rates()
    assert rates["XSMALL"] == 1


def test_monitor_is_created_and_then_assigned() -> None:
    [monitor] = statements("resource_monitor.sql")
    assert monitor.startswith("CREATE RESOURCE MONITOR IF NOT EXISTS LEDGER_MONITOR ")
    assert "RESOURCE_MONITOR = LEDGER_MONITOR" in statements("warehouse.sql")[1]


def test_warehouse_name_matches_the_grants() -> None:
    text = (SECURITY / "grants.sql").read_text(encoding="utf-8")
    names = {g.object_name for g in parse_grants(text) if g.object_kind == "WAREHOUSE"}
    assert names == {"LEDGER_WH"}


def test_clustering_key_columns_exist_in_the_table() -> None:
    [alter] = statements("clustering.sql")
    assert alter == "ALTER TABLE CORE.JOURNAL_LINES CLUSTER BY (PERIOD, ACCOUNT_ID)"
    names = [c.upper() for c in columns("journal_lines")]
    assert "PERIOD" in names and "ACCOUNT_ID" in names


def test_migrations_use_the_warehouse_that_the_ops_file_creates() -> None:
    folder = OPS.parent / "migrations"
    found = set()
    for path in folder.glob("*.sql"):
        text = path.read_text(encoding="utf-8")
        found.update(re.findall(r"\bWAREHOUSE = (\w+)", text, re.IGNORECASE))
    assert found == {"LEDGER_WH"}
    assert statements("warehouse.sql")[0].startswith(
        "CREATE WAREHOUSE IF NOT EXISTS LEDGER_WH "
    )
