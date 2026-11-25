import argparse
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
from synthbiz.generate import Params, generate
from synthbiz.io import write_dataset

from ledgersnow.fake_copy import FakeStage
from ledgersnow.fake_stream import FakeStream
from ledgersnow.migrate import apply, load_migrations
from ledgersnow.warehouse import (
    Batch,
    build_mart,
    load_batch,
    merge_core,
    split_journal_lines,
)

ROOT = Path(__file__).resolve().parent.parent
CLOCK = datetime(2026, 1, 1, tzinfo=UTC)
CORE_HASH = (
    "SELECT md5(string_agg(concat_ws('|', line_id, je_id, line_no, posting_date, "
    "period, account_id, debit_cents, credit_cents, memo, source_type, source_id, "
    "created_by, approved_by, _batch_id, CAST(_loaded_at AS VARCHAR)), ';' "
    "ORDER BY line_id)) FROM CORE.journal_lines"
)
TB_HASH = (
    "SELECT md5(string_agg(concat_ws('|', period, account_id, debit_cents, "
    "credit_cents, balance_cents, line_count), ';' ORDER BY period, account_id)) "
    "FROM MART.trial_balance_snapshot"
)


@dataclass(frozen=True)
class Run:
    seconds: float
    rows_read: int
    rows_written: int
    core_hash: str
    tb_hash: str


@dataclass(frozen=True)
class Row:
    size: str
    months: int
    raw_rows: int
    batch_rows: int
    incremental: list[Run]
    full: list[Run]


def scalar(conn: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    assert row is not None
    return int(row[0])


def text(conn: duckdb.DuckDBPyConnection, sql: str) -> str:
    row = conn.execute(sql).fetchone()
    assert row is not None
    return str(row[0])


def prepare(db_path: Path, work: Path, size: str, months: int) -> tuple[int, int, str]:
    dataset = generate(Params(seed=42, months=months, size=size))
    source = work / "source"
    write_dataset(dataset, source)
    files = split_journal_lines(source / "journal_lines.csv", work / "parts")
    conn = duckdb.connect(str(db_path))
    apply(conn, load_migrations(ROOT / "sql" / "migrations"))
    stage = FakeStage(work / "stage")
    stream = FakeStream("RAW.journal_lines", True)
    for number, file in enumerate(files):
        when = CLOCK + timedelta(minutes=number)
        batch = Batch("journal_lines", file, file.name, file.stem, stage, when)
        load_batch(conn, batch)
        if file != files[-1]:
            merge_core(conn, stream)
            build_mart(conn)
    last = files[-1].name
    new_rows = scalar(
        conn, f"SELECT count(*) FROM RAW.journal_lines WHERE _file_name = '{last}'"
    )
    total = scalar(conn, "SELECT count(*) FROM RAW.journal_lines")
    conn.close()
    return total, new_rows, last


def run_path(db_copy: Path, path: str, last_file: str) -> Run:
    conn = duckdb.connect(str(db_copy))
    stream = FakeStream("RAW.journal_lines", True)
    started = time.perf_counter()
    if path == "full":
        conn.execute("DELETE FROM CORE.journal_lines")
        stream.reset(conn)
        merged = merge_core(conn, stream)
        build_mart(conn, full=True)
    else:
        merged = merge_core(conn, stream)
        build_mart(conn)
    seconds = time.perf_counter() - started
    if path == "full":
        read = scalar(conn, "SELECT count(*) FROM RAW.journal_lines")
        written_tb = scalar(conn, "SELECT count(*) FROM MART.trial_balance_snapshot")
    else:
        read = scalar(
            conn,
            f"SELECT count(*) FROM RAW.journal_lines WHERE _file_name = '{last_file}'",
        )
        written_tb = scalar(
            conn,
            "SELECT count(*) FROM MART.trial_balance_snapshot WHERE period IN "
            "(SELECT DISTINCT period FROM RAW.journal_lines "
            f"WHERE _file_name = '{last_file}')",
        )
    result = Run(
        seconds, read, merged + written_tb, text(conn, CORE_HASH), text(conn, TB_HASH)
    )
    conn.close()
    return result


def measure(size: str, months: int, reps: int, base: Path) -> Row:
    work = base / f"{size}_{months}"
    work.mkdir(parents=True)
    db_path = work / "prepared.duckdb"
    total, new_rows, last = prepare(db_path, work, size, months)
    runs: dict[str, list[Run]] = {"incremental": [], "full": []}
    for number in range(reps):
        for path in runs:
            copy = work / f"{path}_{number}.duckdb"
            shutil.copy2(db_path, copy)
            runs[path].append(run_path(copy, path, last))
            copy.unlink()
    for a, b in zip(runs["incremental"], runs["full"], strict=True):
        if (a.core_hash, a.tb_hash) != (b.core_hash, b.tb_hash):
            raise SystemExit(
                f"result mismatch for {size} {months}: not printing numbers"
            )
    return Row(size, months, total, new_rows, runs["incremental"], runs["full"])


def median_ms(runs: Sequence[Run]) -> float:
    return statistics.median(r.seconds for r in runs) * 1000


def spread(runs: Sequence[Run]) -> str:
    low = min(r.seconds for r in runs) * 1000
    high = max(r.seconds for r in runs) * 1000
    return f"{median_ms(runs):.1f} ({low:.1f} to {high:.1f})"


def machine_line() -> str:
    return (
        f"{platform.system()} {platform.release()} {platform.machine()}, "
        f"Python {platform.python_version()}, DuckDB {duckdb.__version__}, "
        f"{os.cpu_count()} logical CPUs"
    )


def row_ratios(row: Row) -> tuple[float, float]:
    read = row.full[0].rows_read / row.incremental[0].rows_read
    wrote = row.full[0].rows_written / row.incremental[0].rows_written
    return read, wrote


def table(rows: Sequence[Row]) -> str:
    head = (
        "| size | months | rows in RAW | new batch rows "
        "| incremental ms, median (min to max) | full ms, median (min to max) "
        "| time ratio of medians | rows read ratio | rows written ratio |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    )
    lines = []
    for row in rows:
        inc = median_ms(row.incremental)
        full = median_ms(row.full)
        read, wrote = row_ratios(row)
        lines.append(
            f"| {row.size} | {row.months} | {row.raw_rows} | {row.batch_rows} "
            f"| {spread(row.incremental)} | {spread(row.full)} "
            f"| {full / inc:.1f} | {read:.1f} | {wrote:.1f} |"
        )
    return head + "\n".join(lines)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="full rebuild against incremental")
    parser.add_argument("--sizes", default="small,medium,large")
    parser.add_argument("--months", default="12,36")
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--quick", action="store_true", help="equality check only")
    parser.add_argument("--workdir", type=Path)
    args = parser.parse_args(argv)
    sizes = ["small"] if args.quick else args.sizes.split(",")
    months = [3] if args.quick else [int(m) for m in args.months.split(",")]
    reps = 1 if args.quick else args.reps
    if args.workdir is not None:
        args.workdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.workdir) as name:
        rows = [measure(s, m, reps, Path(name)) for s in sizes for m in months]
    if args.quick:
        print(f"equality ok for {len(rows)} dataset(s), no timings in quick mode")
        return 0
    print(f"Machine: {machine_line()}")
    print(f"Median of {reps} runs, seed 42, DuckDB fake, not Snowflake.")
    print()
    print(table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
