import importlib.util
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import duckdb
from synthbiz.generate import Params, generate
from synthbiz.io import write_dataset

from ledgersnow.migrate import load_migrations
from ledgersnow.plainfile import fill, replace_into
from ledgersnow.proof.names import ProofNames, rename
from ledgersnow.release import check_name, release_statements
from ledgersnow.sqlcheck import scan
from ledgersnow.warehouse import SQL_DIR, copy_to, split_journal_lines

ACCOUNT_ROLE = "ACCOUNTADMIN"
SEED = 42
MONTHS = 3
DYNAMIC_TABLE_VERSION = 7
TASK_VERSION = 8
STAGE = "@RAW.ledger_stage"
FOLDER_RE = re.compile(r"[^'\\\x00-\x1f]+")
PERIOD_RE = re.compile(r"\d{4}-\d{2}")
QUOTA = 2
WAIT_TASK = 60
WAIT_TRAVEL = 20
TRAVEL_OFFSET = 10
STREAM = "RAW.JOURNAL_LINES_STREAM"
DT = "MART.dt_trial_balance_monthly"
ANALYSIS = (
    "SELECT COUNT(*) AS rows_seen, COUNT_IF(created_by = '***MASKED***') AS "
    "masked_rows, COUNT(DISTINCT source_type) AS source_types FROM {db}.{table}"
)
NO_SECONDARY = "USE SECONDARY ROLES NONE"


def role_statements(role: str) -> list[str]:
    return [f"USE ROLE {role}", NO_SECONDARY]


ROLE_TABLES = (
    ("LEDGER_LOADER", "CORE.journal_lines"),
    ("LEDGER_ANALYST", "MART.FCT_GL_LINE"),
    ("LEDGER_VIEWER", "MART.FCT_GL_LINE"),
)


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class Step:
    name: str
    role: str
    statements: tuple[str, ...]
    when_failed: str = ""


@dataclass(frozen=True)
class DataFiles:
    folder: str
    periods: tuple[str, ...]
    counts: Mapping[str, int]
    parquet: bool


def check_folder(folder: str) -> str:
    if FOLDER_RE.fullmatch(folder) is None:
        raise PlanError("folder text must not hold a quote, backslash or control")
    return folder


def code_only(text: str) -> list[str]:
    out = []
    for segs in scan(text)[0]:
        code = "".join(t for kind, t in segs if kind != "comment").strip()
        if code:
            out.append(code)
    return out


def sql_file(path: Path, names: ProofNames) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise PlanError(f"cannot read {path.name}: {err.strerror}") from err
    return code_only(rename(text, names))


def _write(target: Path, write: Callable[[Path], None]) -> None:
    try:
        replace_into(target, write)
    except OSError as err:
        raise PlanError(f"cannot write {target.name}: {err.strerror}") from err


def prepare_data(work: Path, *, parquet: bool, folder: str | None = None) -> DataFiles:
    if parquet and importlib.util.find_spec("pyarrow") is None:
        raise PlanError("pyarrow is needed for the Parquet batch, or use --no-parquet")
    dataset = generate(Params(seed=SEED, months=MONTHS))
    source = work / "source"
    write_dataset(dataset, source)
    upload = work / "upload"
    files = split_journal_lines(source / "journal_lines.csv", upload)
    accounts = (source / "chart_of_accounts.csv").read_bytes()
    _write(upload / "chart_of_accounts.csv", partial(fill, accounts))
    periods = tuple(f.stem.removeprefix("journal_lines_") for f in files)
    if len(periods) != MONTHS:
        raise PlanError(f"expected {MONTHS} periods, found {len(periods)}")
    conn = duckdb.connect()
    reader = "read_csv(?, header = true, all_varchar = true)"
    rows = conn.execute(
        f"SELECT period, count(*) FROM {reader} GROUP BY period ORDER BY 1",
        [str(source / "journal_lines.csv")],
    ).fetchall()
    counts = {str(p): int(n) for p, n in rows}
    if parquet:
        write_dataset(dataset, work / "pq", "parquet")
        target = upload / f"journal_lines_{periods[-1]}.parquet"
        src = work / "pq" / "journal_lines.parquet"
        query = "SELECT * FROM read_parquet(?) WHERE period = ?"
        params: list[object] = [str(src), periods[-1]]
        _write(target, partial(copy_to, conn, query, params, "FORMAT PARQUET"))
    conn.close()
    return DataFiles(check_folder(folder or str(upload)), periods, counts, parquet)


def put(folder: str, name: str) -> str:
    check_folder(name)
    return (
        f"PUT 'file://{folder}/{name}' {STAGE} AUTO_COMPRESS = FALSE OVERWRITE = TRUE"
    )


def context(names: ProofNames) -> list[str]:
    return [f"USE DATABASE {names.database}", f"USE WAREHOUSE {names.warehouse}"]


def exists_statements(names: ProofNames) -> list[str]:
    like = f"LIKE '{names.database}%'"
    return [
        f"SHOW DATABASES {like}",
        f"SHOW WAREHOUSES {like}",
        f"SHOW RESOURCE MONITORS {like}",
        f"SHOW ROLES {like}",
    ]


def found_rows(
    names: ProofNames, rows: Sequence[tuple[object, ...]]
) -> list[tuple[object, ...]]:
    prefix = names.database.upper()
    return [r for r in rows if any(str(c).upper().startswith(prefix) for c in r[:2])]


def preflight_statements(names: ProofNames) -> list[str]:
    return ["SELECT CURRENT_ROLE()"] + exists_statements(names)


def monitor_statement(names: ProofNames) -> str:
    return (
        f"CREATE RESOURCE MONITOR {names.monitor} WITH\n"
        f"    CREDIT_QUOTA = {QUOTA}\n"
        "    FREQUENCY = MONTHLY\n"
        "    START_TIMESTAMP = IMMEDIATELY\n"
        "    TRIGGERS\n"
        "        ON 50 PERCENT DO NOTIFY\n"
        "        ON 90 PERCENT DO SUSPEND\n"
        "        ON 100 PERCENT DO SUSPEND_IMMEDIATE"
    )


def account_grants(names: ProofNames) -> list[str]:
    role = names.run_role
    privileges = [
        "CREATE DATABASE",
        "CREATE ROLE",
        "EXECUTE TASK",
        "EXECUTE MANAGED TASK",
        "APPLY MASKING POLICY",
        "APPLY ROW ACCESS POLICY",
    ]
    return [f"GRANT {p} ON ACCOUNT TO ROLE {role}" for p in privileges]


def usage_statement(names: ProofNames) -> str:
    return (
        "SELECT SUM(CREDITS_USED) AS credits_used, COUNT(*) AS rows_seen FROM "
        "SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY "
        f"WHERE WAREHOUSE_NAME = '{names.warehouse}'"
    )


def teardown_statements(names: ProofNames) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for name in (names.clone_past, names.clone, names.database):
        out.append((ACCOUNT_ROLE, f"DROP DATABASE IF EXISTS {name}"))
    out.append((ACCOUNT_ROLE, f"DROP WAREHOUSE IF EXISTS {names.warehouse}"))
    out.append((ACCOUNT_ROLE, f"DROP RESOURCE MONITOR IF EXISTS {names.monitor}"))
    for _, role in names.roles:
        out.append((ACCOUNT_ROLE, f"DROP ROLE IF EXISTS {role}"))
    out.append((ACCOUNT_ROLE, f"DROP ROLE IF EXISTS {names.run_role}"))
    return out


def account_steps(names: ProofNames, sql_dir: Path) -> list[Step]:
    ops = sql_file(sql_dir / "ops" / "warehouse.sql", names)
    create_wh, attach = ops
    wh, run = names.warehouse, names.run_role
    return [
        Step("resource_monitor", ACCOUNT_ROLE, (monitor_statement(names),)),
        Step(
            "run_role",
            ACCOUNT_ROLE,
            (
                f"CREATE ROLE {run}",
                f"GRANT ROLE {run} TO ROLE SYSADMIN",
                *account_grants(names),
            ),
        ),
        Step(
            "warehouse",
            ACCOUNT_ROLE,
            (
                create_wh,
                attach,
                f"GRANT OWNERSHIP ON WAREHOUSE {wh} TO ROLE {run} COPY CURRENT GRANTS",
            ),
        ),
    ]


def migration_steps(names: ProofNames, sql_dir: Path) -> list[Step]:
    run = names.run_role
    ctx = context(names)
    plain: list[str] = []
    dynamic: list[str] = []
    tasks: list[str] = []
    for m in load_migrations(sql_dir / "migrations"):
        found = code_only(rename(m.sql, names))
        if m.version == DYNAMIC_TABLE_VERSION:
            dynamic = found
        elif m.version == TASK_VERSION:
            tasks = found
        else:
            plain += found
    if len(dynamic) != 1 or "REFRESH_MODE = INCREMENTAL" not in dynamic[0]:
        raise PlanError("the dynamic table migration has an unexpected shape")
    auto = dynamic[0].replace("REFRESH_MODE = INCREMENTAL", "REFRESH_MODE = AUTO")
    return [
        Step(
            "database",
            run,
            (f"CREATE DATABASE {names.database}", *ctx),
        ),
        Step("migrations", run, (*ctx, *plain)),
        Step("dynamic_table_incremental", run, (*ctx, dynamic[0])),
        Step("dynamic_table_auto", run, (*ctx, auto), "dynamic_table_incremental"),
        Step("task_graph", run, (*ctx, *tasks)),
    ]


def count_raw(label: str) -> str:
    return (
        f"SELECT COUNT(*) AS {label}, COUNT(DISTINCT line_id) AS distinct_lines "
        "FROM RAW.journal_lines"
    )


def load_steps(names: ProofNames, data: DataFiles, sql_dir: Path) -> list[Step]:
    run, folder, ctx = names.run_role, data.folder, context(names)
    first, second, third = data.periods
    chart = sql_file(sql_dir / "load" / "copy_chart_of_accounts.sql", names)[0]
    merge = sql_file(sql_dir / "load" / "merge_chart_of_accounts.sql", names)[0]
    csv_copy, parquet_copy = sql_file(
        sql_dir / "load" / "copy_journal_lines.sql", names
    )
    steps = [
        Step(
            "load_first_batch",
            run,
            (
                *ctx,
                put(folder, "chart_of_accounts.csv"),
                put(folder, f"journal_lines_{first}.csv"),
                chart,
                merge,
                "SELECT COUNT(*) AS core_accounts FROM CORE.chart_of_accounts",
                csv_copy,
                count_raw("raw_rows_after_first_copy"),
                csv_copy,
                count_raw("raw_rows_after_second_copy"),
                f"{csv_copy}\nFORCE = TRUE",
                count_raw("raw_rows_after_force_copy"),
            ),
        ),
        Step(
            "load_second_batch",
            run,
            (
                *ctx,
                put(folder, f"journal_lines_{second}.csv"),
                csv_copy,
                count_raw("raw_rows_after_second_batch"),
            ),
        ),
    ]
    if data.parquet:
        steps.append(
            Step(
                "load_parquet_batch",
                run,
                (
                    *ctx,
                    put(folder, f"journal_lines_{third}.parquet"),
                    parquet_copy,
                    count_raw("raw_rows_after_parquet_batch"),
                ),
            )
        )
    return steps


def capture_step(names: ProofNames) -> Step:
    return Step(
        "change_capture",
        names.run_role,
        (
            *context(names),
            f"SELECT SYSTEM$STREAM_HAS_DATA('{STREAM}') AS has_data_before",
            "EXECUTE TASK CORE.task_ledger_root",
            f"SELECT SYSTEM$WAIT({WAIT_TASK})",
            "SELECT name, state, error_message FROM TABLE("
            "INFORMATION_SCHEMA.TASK_HISTORY(RESULT_LIMIT => 20)) "
            "ORDER BY scheduled_time DESC",
            f"SELECT SYSTEM$STREAM_HAS_DATA('{STREAM}') AS has_data_after",
            "SELECT COUNT(*) AS core_rows, COUNT(DISTINCT line_id) AS "
            "core_distinct_lines FROM CORE.journal_lines",
            f"ALTER DYNAMIC TABLE {DT} REFRESH",
            "SHOW DYNAMIC TABLES LIKE 'DT_TRIAL_BALANCE_MONTHLY' IN SCHEMA MART",
            "SELECT COUNT(*) AS trial_balance_rows, SUM(debit_cents) AS "
            f"debit_cents, SUM(credit_cents) AS credit_cents FROM {DT}",
        ),
    )


def snowpark_step(
    names: ProofNames, data: DataFiles, snow_dir: str, sql_dir: Path
) -> Step:
    register = sql_file(sql_dir / "snowpark" / "register.sql", names)
    return Step(
        "snowpark",
        names.run_role,
        (
            *context(names),
            put(check_folder(snow_dir), "sp_reconcile.py"),
            put(snow_dir, "udf_aging.py"),
            *register,
            f"CALL META.reconcile('{data.periods[0]}')",
            "SELECT META.aging_bucket(45) AS bucket_45, "
            "META.aging_bucket(NULL) AS bucket_null",
            "SELECT * FROM META.reconcile_result ORDER BY period",
        ),
    )


def security_step(names: ProofNames, sql_dir: Path) -> Step:
    db = names.database
    statements = [
        *context(names),
        f"SELECT COUNT(*) AS rows_before_policies FROM {db}.CORE.journal_lines",
    ]
    for name in ("roles.sql", "grants.sql", "policies.sql"):
        statements += sql_file(sql_dir / "security" / name, names)
    statements.append(
        f"SELECT COUNT(*) AS rows_seen_by_owner FROM {db}.CORE.journal_lines"
    )
    for dev, table in ROLE_TABLES:
        statements += role_statements(names.role(dev))
        statements.append(ANALYSIS.format(db=db, table=table))
    statements += role_statements(names.run_role)
    return Step("security", names.run_role, tuple(statements))


def policy_read(db: str) -> list[str]:
    check_name(db, "database name")
    return [
        f"USE SCHEMA {db}.INFORMATION_SCHEMA",
        "SELECT * FROM TABLE(POLICY_REFERENCES(REF_ENTITY_NAME => "
        f"'{db}.CORE.JOURNAL_LINES', REF_ENTITY_DOMAIN => 'TABLE'))",
    ]


def time_travel_step(names: ProofNames) -> Step:
    db, demo = names.database, f"{names.database}.META.tt_demo"
    past = release_statements(
        db, at_offset_seconds=TRAVEL_OFFSET, clone_name=names.clone_past
    )
    return Step(
        "time_travel",
        names.run_role,
        (
            *context(names),
            f"CREATE TABLE {demo} (n NUMBER)",
            f"INSERT INTO {demo} VALUES (1)",
            f"SELECT SYSTEM$WAIT({WAIT_TRAVEL})",
            f"INSERT INTO {demo} VALUES (2)",
            f"SELECT COUNT(*) AS rows_now FROM {demo}",
            "SELECT COUNT(*) AS rows_10_seconds_ago FROM "
            f"{demo} AT (OFFSET => -{TRAVEL_OFFSET})",
            past[0],
            f"SELECT COUNT(*) AS past_clone_rows FROM {names.clone_past}.META.tt_demo",
        ),
    )


def clone_policies_step(names: ProofNames) -> Step:
    db = names.database
    clone = release_statements(db, at_offset_seconds=None, clone_name=names.clone)
    return Step(
        "clone_policies",
        names.run_role,
        (
            *context(names),
            *clone,
            *policy_read(db),
            f"SELECT COUNT(*) AS clone_rows FROM {names.clone}.META.tt_demo",
        ),
    )


def undrop_step(names: ProofNames) -> Step:
    demo = f"{names.database}.META.tt_demo"
    return Step(
        "undrop",
        names.run_role,
        (
            *context(names),
            f"DROP TABLE {demo}",
            f"UNDROP TABLE {demo}",
            f"SELECT COUNT(*) AS rows_after_undrop FROM {demo}",
        ),
    )


def build_steps(
    names: ProofNames,
    data: DataFiles,
    snow_dir: str,
    sql_dir: Path = SQL_DIR,
) -> list[Step]:
    steps = account_steps(names, sql_dir) + migration_steps(names, sql_dir)
    steps += load_steps(names, data, sql_dir)
    steps.append(capture_step(names))
    steps.append(snowpark_step(names, data, snow_dir, sql_dir))
    steps.append(security_step(names, sql_dir))
    steps.append(time_travel_step(names))
    steps.append(clone_policies_step(names))
    steps.append(undrop_step(names))
    return steps
