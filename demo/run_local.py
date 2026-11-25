import argparse
import os
import stat
import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
from duckdb import DuckDBPyConnection as Connection
from report import (
    NOT_RUN,
    RAN,
    TEXT,
    BatchRow,
    Facts,
    Feature,
    PeriodRow,
    RoleRow,
    render,
)
from synthbiz.generate import Params, generate
from synthbiz.io import write_dataset

from ledgersnow.fake_copy import FakeStage, copy_into
from ledgersnow.fake_stream import FakeStream
from ledgersnow.migrate import apply, load_migrations
from ledgersnow.policy import install_macros, with_session_roles
from ledgersnow.schema import TABLES
from ledgersnow.snow.udf_aging import aging_bucket
from ledgersnow.warehouse import (
    Batch,
    build_mart,
    load_batch,
    merge_accounts,
    merge_core,
    split_journal_lines,
)

ROOT = Path(__file__).resolve().parent.parent
SQL = ROOT / "sql"
CLOCK = datetime(2026, 1, 1, tzinfo=UTC)
ROLES = ("LEDGER_LOADER", "LEDGER_ANALYST", "LEDGER_VIEWER")
AGING_DAYS = (-1, 0, 30, 31, 91)
PLANTED_ID = "PLANTED-1"
PLANTED_DEBIT = 12_345
HEADER = ",".join(TABLES["journal_lines"].columns) + "\n"
MASK = "***MASKED***"
VISIBLE = "SECURITY.rap_source_type(source_type)"


class DemoError(ValueError):
    pass


def scalar(conn: Connection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    assert row is not None
    return int(row[0])


def planted_file(folder: Path, period: str) -> Path:
    path = folder / "journal_lines_planted.csv"
    row = (
        f"{PLANTED_ID},JE-{PLANTED_ID},1,{period}-01,{period},1000,"
        f"{PLANTED_DEBIT},0,planted,MANUAL,,USER_A,\n"
    )
    path.write_text(HEADER + row, encoding="utf-8")
    return path


def role_row(conn: Connection, role: str) -> RoleRow:
    with_session_roles(conn, [role])
    seen = scalar(conn, f"SELECT count(*) FROM CORE.journal_lines WHERE {VISIBLE}")
    masked = scalar(
        conn,
        "SELECT count(*) FROM CORE.journal_lines WHERE "
        f"{VISIBLE} AND SECURITY.mask_created_by(created_by) = '{MASK}'",
    )
    rows = conn.execute(
        "SELECT DISTINCT SECURITY.mask_created_by(created_by) FROM "
        f"CORE.journal_lines WHERE {VISIBLE} ORDER BY 1 LIMIT 3"
    ).fetchall()
    return RoleRow(role, seen, masked, tuple(str(r[0]) for r in rows))


def snowpark_summary(conn: Connection, period: str) -> str | None:
    try:
        from snowflake.snowpark import Session
        from snowflake.snowpark.types import (
            LongType,
            StringType,
            StructField,
            StructType,
        )
    except ImportError:
        return None
    from ledgersnow.snow.sp_reconcile import RESULT_COLUMNS, reconcile

    session = Session.builder.config("local_testing", True).create()
    lines = StructType(
        [
            StructField("LINE_ID", StringType()),
            StructField("PERIOD", StringType()),
            StructField("DEBIT_CENTS", LongType()),
            StructField("CREDIT_CENTS", LongType()),
        ]
    )
    result = StructType(
        [
            StructField(c, StringType() if c == "PERIOD" else LongType())
            for c in RESULT_COLUMNS
        ]
    )
    rows = conn.execute(
        "SELECT line_id, period, debit_cents, credit_cents FROM CORE.journal_lines"
    ).fetchall()
    frame = session.create_dataframe([list(r) for r in rows], schema=lines)
    frame.write.save_as_table("CORE.journal_lines", mode="overwrite")
    empty = session.create_dataframe([], schema=result)
    empty.write.save_as_table("META.reconcile_result", mode="overwrite")
    return reconcile(session, period)


def features(core: int, raw: int, snow: bool) -> tuple[Feature, ...]:
    snow_label = RAN if snow else NOT_RUN
    return (
        Feature(
            "Tables, views, MERGE, window functions",
            RAN,
            f"{core} rows in CORE on DuckDB",
        ),
        Feature(
            "COPY INTO and stages (model)",
            RAN,
            f"{raw} rows in RAW after a forced reload",
        ),
        Feature(
            "COPY, stage and file format statements",
            TEXT,
            "read by the SQL rules, never executed",
        ),
        Feature("Streams (model)", RAN, "an offset in Python moved by each merge"),
        Feature(
            "Stream, task and dynamic table statements",
            TEXT,
            "read by the SQL rules, never executed",
        ),
        Feature("Pipe", NOT_RUN, "written and linted only"),
        Feature("Policy bodies", RAN, "run as DuckDB macros under three role sets"),
        Feature("Roles, grants, policy attachment", TEXT, "grant model and text rules"),
        Feature(
            "Snowpark handlers", snow_label, "local testing mode, DataFrame API only"
        ),
        Feature(
            "Resource monitor, warehouse, clone, Time Travel",
            TEXT,
            "built as text, never executed",
        ),
        Feature(
            "Anything on a real account",
            NOT_RUN,
            "docs/proof.md describes the proof script, which has not been run against an account",
        ),
    )


def collect(work: Path, *, planted: bool) -> Facts:
    dataset = generate(Params(seed=42, months=3))
    source = work / "source"
    write_dataset(dataset, source)
    files = split_journal_lines(source / "journal_lines.csv", work / "parts")
    if planted:
        files.append(planted_file(work / "parts", files[-1].stem[-7:]))
    conn = duckdb.connect()
    apply(conn, load_migrations(SQL / "migrations"))
    stage = FakeStage(work / "stage")
    stream = FakeStream("RAW.journal_lines", True)
    clock = CLOCK
    chart = Batch(
        "chart_of_accounts",
        source / "chart_of_accounts.csv",
        "chart_of_accounts.csv",
        "chart",
        stage,
        clock,
    )
    load_batch(conn, chart)
    merge_accounts(conn)
    batches = []
    for number, file in enumerate(files, start=1):
        clock = CLOCK + timedelta(minutes=number)
        result = load_batch(
            conn, Batch("journal_lines", file, file.name, file.stem, stage, clock)
        )
        merge_core(conn, stream)
        build_mart(conn)
        batches.append(BatchRow(file.name, result.files_loaded, result.rows_loaded))
    again = copy_into(conn, "journal_lines", stage, r"journal_lines.*[.]csv", now=clock)
    first = files[0]
    forced = load_batch(
        conn,
        Batch(
            "journal_lines",
            first,
            first.name,
            "forced",
            stage,
            clock + timedelta(minutes=1),
            True,
        ),
    )
    merge_core(conn, stream)
    build_mart(conn)
    raw = scalar(conn, "SELECT count(*) FROM RAW.journal_lines")
    core = scalar(conn, "SELECT count(*) FROM CORE.journal_lines")
    periods = tuple(
        PeriodRow(str(p), int(n), int(d), int(c))
        for p, n, d, c in conn.execute(
            "SELECT period, sum(line_count), sum(debit_cents), sum(credit_cents) "
            "FROM MART.trial_balance_snapshot GROUP BY period ORDER BY 1"
        ).fetchall()
    )
    install_macros(conn, SQL / "security" / "policies.sql")
    roles = tuple(role_row(conn, r) for r in ROLES)
    summary = snowpark_summary(conn, periods[-1].period)
    aging = tuple((str(d), str(aging_bucket(d))) for d in AGING_DAYS)
    conn.close()
    assert forced.files_loaded == 1
    return Facts(
        planted,
        tuple(batches),
        again.files_loaded,
        raw,
        core,
        periods,
        roles,
        aging,
        summary,
        features(core, raw, summary is not None),
    )


def write_report(folder: Path, text: str) -> Path:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        info = folder.lstat()
    except OSError as err:
        raise DemoError(f"cannot use output folder: {err.strerror}") from err
    if not stat.S_ISDIR(info.st_mode):
        raise DemoError("output folder is not a plain folder")
    target = folder / "report.html"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        fd = os.open(target, flags, 0o644)
    except FileExistsError as err:
        raise DemoError("report.html already exists, nothing was changed") from err
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="demo/run_local.py")
    parser.add_argument("--out", required=True)
    parser.add_argument("--planted", action="store_true")
    args = parser.parse_args(list(argv))
    try:
        with tempfile.TemporaryDirectory(prefix="ledgersnow-demo-") as work:
            facts = collect(Path(work), planted=args.planted)
        target = write_report(Path(args.out), render(facts))
    except DemoError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"report written to {str(target).encode('unicode_escape').decode('ascii')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
