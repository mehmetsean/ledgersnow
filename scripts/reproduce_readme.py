"""Tie README numbers to docs/benchmark.md and fresh runs.

The speed check reads listed words, not meaning. A README sentence with a
word from SPEED_WORDS fails unless it is in ALLOWED_SPEED, so a speed claim
phrased with other words still passes.
"""

import importlib.util
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
HEADLINE = ("medium", 12)
OPENING_END = "\n## What is built"


def load_bench() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "bench_run", ROOT / "benchmarks" / "run.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["bench_run"] = module
    spec.loader.exec_module(module)
    return module


def scratch_dir() -> str | None:
    base = os.environ.get("TZ_SCRATCH")
    if not base:
        return None
    folder = Path(base) / "tmp"
    if folder.is_dir():
        return str(folder)
    return None


def fresh_ratios(
    sets: Sequence[tuple[str, int]],
) -> dict[tuple[str, int], tuple[int, int, float, float]]:
    bench = load_bench()
    out = {}
    with tempfile.TemporaryDirectory(dir=scratch_dir()) as name:
        for size, months in sets:
            row = bench.measure(size, months, 1, Path(name))
            read, wrote = bench.row_ratios(row)
            out[(size, months)] = (row.raw_rows, row.batch_rows, read, wrote)
    return out


def table_rows(text: str) -> dict[tuple[str, int], list[str]]:
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 9 and cells[1].isdigit():
            rows[(cells[0], int(cells[1]))] = cells
    return rows


def compare(
    fresh: dict[tuple[str, int], tuple[int, int, float, float]],
    readme: str,
    benchmark_md: str,
    versions: Sequence[int],
) -> list[str]:
    problems = []
    listed = table_rows(benchmark_md)
    for key, (raw, batch, read, wrote) in sorted(fresh.items()):
        cells = listed.get(key)
        if cells is None:
            problems.append(f"benchmark.md has no row for {key}")
            continue
        want = [str(raw), str(batch), f"{read:.1f}", f"{wrote:.1f}"]
        have = [cells[2], cells[3], cells[7], cells[8]]
        if want != have:
            problems.append(f"benchmark.md row {key}: expected {want}, found {have}")
    if HEADLINE in fresh:
        phrase = f"{fresh[HEADLINE][2]:.1f} times as many input rows"
        if OPENING_END not in readme:
            problems.append(f"README has no {OPENING_END.strip()!r} heading")
        if phrase not in readme:
            problems.append(f"README does not say: {phrase}")
        elif OPENING_END in readme and phrase not in readme.split(OPENING_END)[0]:
            problems.append(f"README opening does not say: {phrase}")
        pair = f"{fresh[HEADLINE][0]} over {fresh[HEADLINE][1]}"
        for label, text in (("README", readme), ("benchmark.md", benchmark_md)):
            if pair not in text:
                problems.append(f"{label} does not say: {pair}")
    problems += time_problems(readme, benchmark_md)
    printed = f"`{list(versions)}`"
    if printed not in readme:
        problems.append(f"README does not show the migration list {printed}")
    return problems


TIME_NOTE = "a rerun can show the full rebuild as faster than the incremental path"
SIZE_NOTE = "input size ratio by construction"
EQUAL_NOTE = "In one recorded session the two timings were about equal at that set"
NO_SPEED_NOTE = "this repo makes no speed claim"
ONE_NOTE = "The time ratio at that set was about"
EQUAL_BAND = (0.9, 1.1)
RANGE_CLAIM = re.compile(
    r"between\s+\d+(?:\.\d+)?\s+and\s+\d+(?:\.\d+)?\s+(?:times|across)", re.IGNORECASE
)
SPEED_WORDS = re.compile(
    r"\b(?:fast\w*|slow\w*|quick\w*|speed\w*|twice|half\s+the\s+time"
    r"|timings?|time\s+ratio|same\s+time|as\s+long|longer|shorter|equal\w*"
    r"|outperform\w*|beats?|times\b(?!\s+as\s+many\b)"
    r"|\d+(?:\.\d+)?\s*(?:x|ms|s|sec\w*|milliseconds?|minutes?))\b",
    re.IGNORECASE,
)
ALLOWED_SPEED = (
    "This is an input size ratio by construction (rows in `RAW` over rows in "
    "the new batch: 3618 over 338), not a speed result.",
    "In one recorded session the two timings were about equal at that set "
    "([docs/benchmark.md](docs/benchmark.md)).",
    "Nothing reruns them, so this repo makes no speed claim.",
    "The clustering key file is optional and makes no speed claim: the "
    "documentation describes clustering for tables of multiple terabytes, and "
    "this data is far smaller.",
    "It compares both final tables first and prints the timings only if they match.",
    "Timings vary from run to run, and at 12 months the two paths take about "
    "the same time, so a rerun can show the full rebuild as faster than the "
    "incremental path.",
    "Quote the row ratio, not a time ratio.",
    "`scripts/reproduce_readme.py --check` refuses a README sentence with a "
    "listed speed word (such as faster, twice or time ratio) unless the "
    "sentence is on its allowed list.",
)
BLOCK_LINE = re.compile(r"(?:[-*+]\s|#|\||\d+\.\s|```)")
MARKER = re.compile(r"^(?:[-*+]|#+|\d+\.)\s+")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def blocks(text: str) -> list[str]:
    out: list[str] = []
    closed = True
    for line in text.split("\n"):
        flat = " ".join(line.split())
        if not flat:
            closed = True
            continue
        if closed or BLOCK_LINE.match(flat):
            out.append(flat)
        else:
            out[-1] += " " + flat
        closed = flat.startswith(("#", "|", "```"))
    return out


def sentences(text: str) -> list[str]:
    out = []
    for block in blocks(text):
        out += [s for s in SENTENCE_END.split(MARKER.sub("", block)) if s]
    return out


def speed_sentences(text: str) -> list[str]:
    return [
        s for s in sentences(text) if SPEED_WORDS.search(s) and s not in ALLOWED_SPEED
    ]


GROWS = re.compile(r"larger\s+for\s+the\s+larger\s+sets", re.IGNORECASE)


def time_problems(readme: str, benchmark_md: str) -> list[str]:
    problems = []
    for label, text in (("README", readme), ("benchmark.md", benchmark_md)):
        for note in (TIME_NOTE, SIZE_NOTE):
            if note not in text:
                problems.append(f"{label} does not say: {note}")
        if RANGE_CLAIM.search(text):
            problems.append(f"{label} claims a range for the time ratio")
        if GROWS.search(text):
            problems.append(f"{label} says the time ratio grows with the data")
    for note in (EQUAL_NOTE, NO_SPEED_NOTE):
        if note not in readme:
            problems.append(f"README does not say: {note}")
    for sentence in speed_sentences(readme):
        problems.append(f"README compares the speed of the two paths: {sentence}")
    row = table_rows(benchmark_md).get(HEADLINE)
    if row is None:
        problems.append(f"benchmark.md has no time ratio for {HEADLINE}")
        return problems
    if f"{ONE_NOTE} {row[6]} (" not in benchmark_md:
        problems.append(f"benchmark.md does not say: {ONE_NOTE} {row[6]}")
    if EQUAL_NOTE in readme and not about_equal(row[6]):
        problems.append(
            f"README says the timings were about equal, but the time ratio is {row[6]}"
        )
    return problems


def about_equal(cell: str) -> bool:
    try:
        value = float(cell)
    except ValueError:
        return False
    return EQUAL_BAND[0] <= value <= EQUAL_BAND[1]


NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four"}
COUNT_RULE = (
    "not counting the `USE ROLE` line and the `USE SECONDARY ROLES NONE` line "
    "at the start of each step, and not counting the preflight, usage and "
    "teardown sections"
)


def phrases(
    batches: Sequence[int],
    raw_rows: int,
    core_rows: int,
    period: str,
    difference: str,
    steps: int,
    statements: int,
    reload_files: int,
    roles: int,
) -> list[str]:
    listed = ", ".join(str(n) for n in batches)
    loaded = "no file" if reload_files == 0 else f"{reload_files} files"
    return [
        f"The demo loads {core_rows} journal lines in {len(batches)} batches ({listed})",
        f"After a forced reload RAW holds {raw_rows} rows and CORE keeps {core_rows}",
        f"leaves {period} out of balance by {difference}",
        f"The plan has {steps} steps and {statements} statements",
        COUNT_RULE,
        f"A second COPY loads {loaded}",
        f"the `created_by` column as {NUMBER_WORDS[roles]} roles see it",
    ]


def missing(readme: str, wanted: Sequence[str]) -> list[str]:
    return [f"README does not say: {p}" for p in wanted if p not in readme]


def fresh_phrases() -> list[str]:
    sys.path.insert(0, str(ROOT / "demo"))
    import report
    import run_local

    from ledgersnow.proof.names import make_names
    from ledgersnow.proof.plan import build_steps, prepare_data

    with tempfile.TemporaryDirectory(dir=scratch_dir()) as name:
        base = Path(name)
        clean = run_local.collect(base / "clean", planted=False)
        planted = run_local.collect(base / "planted", planted=True)
        data = prepare_data(base / "proof", parquet=True, folder="<DATA_DIR>")
    steps = build_steps(make_names("0A1B2C3D"), data, "<PACKAGE_DIR>")
    last = planted.periods[-1]
    return phrases(
        [b.rows_loaded for b in clean.batches],
        clean.forced_raw_rows,
        clean.core_rows,
        last.period,
        report.cents(last.debit_cents - last.credit_cents),
        len(steps),
        sum(len(s.statements) for s in steps),
        clean.reload_files_loaded,
        len(clean.roles),
    )


def main(argv: Sequence[str]) -> int:
    if list(argv) != ["--check"]:
        print("usage: reproduce_readme.py --check")
        return 2
    sys.path.insert(0, str(ROOT / "src"))
    from ledgersnow.migrate import load_migrations

    versions = [m.version for m in load_migrations(ROOT / "sql" / "migrations")]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    benchmark_md = (ROOT / "docs" / "benchmark.md").read_text(encoding="utf-8")
    wanted = [(s, m) for s in ("small", "medium", "large") for m in (12, 36)]
    problems = compare(fresh_ratios(wanted), readme, benchmark_md, versions)
    extra = fresh_phrases()
    problems += missing(readme, extra)
    for problem in problems:
        print(problem)
    if problems:
        return 1
    print(
        f"readme numbers ok: {len(wanted)} dataset rows, the migration list "
        f"and {len(extra)} demo and proof numbers"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
