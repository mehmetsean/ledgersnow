import importlib.util
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
HEADLINE = ("medium", 12)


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
        if phrase not in readme:
            problems.append(f"README does not say: {phrase}")
    printed = f"`{list(versions)}`"
    if printed not in readme:
        problems.append(f"README does not show the migration list {printed}")
    return problems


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
    for problem in problems:
        print(problem)
    if problems:
        return 1
    print(f"readme numbers ok: {len(wanted)} dataset rows and the migration list")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
