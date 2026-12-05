import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "reproduce_readme", ROOT / "scripts" / "reproduce_readme.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TABLE = (
    "| size | months | a | b | c | d | e | f | g |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    "| medium | 12 | 3618 | 338 | 1 | 2 | 1.0 | 10.7 | 10.8 |\n"
)
FRESH = {("medium", 12): (3618, 338, 10.7, 10.8)}
TIME = "a rerun can show the full rebuild as faster than the incremental path"
SIZE = "input size ratio by construction"
EQUAL = "In one recorded session the two timings were about equal at that set"
NOSPEED = "this repo makes no speed claim"
ONE = "The time ratio at that set was about 1.0"
OVER = "3618 over 338"
HEAD = "\n## What is built\n"
README_NOTE = f"{TIME} {SIZE} {EQUAL}. {NOSPEED} {OVER}"
BENCH = TABLE + f"{TIME} {SIZE} {ONE} (33.0 ms against 33.9 ms) {OVER}"
GOOD = f"had 10.7 times as many input rows{HEAD}`[1, 2]` {README_NOTE}"


def test_matching_numbers_give_no_problem() -> None:
    script = load()
    assert script.compare(FRESH, GOOD, BENCH, [1, 2]) == []


def test_the_headline_number_must_be_in_the_opening() -> None:
    script = load()
    late = f"intro{HEAD}had 10.7 times as many input rows and `[1, 2]` {README_NOTE}"
    found = script.compare(FRESH, late, BENCH, [1, 2])
    assert found == ["README opening does not say: 10.7 times as many input rows"]


def test_the_opening_may_have_its_own_sections() -> None:
    script = load()
    early = f"intro\n## The result\n{GOOD}"
    assert script.compare(FRESH, early, BENCH, [1, 2]) == []


def test_a_readme_without_the_opening_end_is_reported() -> None:
    script = load()
    found = script.compare(FRESH, GOOD.replace(HEAD, "\n"), BENCH, [1, 2])
    assert found == ["README has no '## What is built' heading"]


def test_each_wrong_number_is_reported() -> None:
    script = load()
    readme = "had 11.0 times as many input rows"
    found = script.compare(FRESH, readme, TABLE.replace("338", "339"), [1, 2])
    assert found == [
        "benchmark.md row ('medium', 12): expected ['3618', '338', '10.7', '10.8'], "
        "found ['3618', '339', '10.7', '10.8']",
        "README has no '## What is built' heading",
        "README does not say: 10.7 times as many input rows",
        f"README does not say: {OVER}",
        f"benchmark.md does not say: {OVER}",
        *[f"README does not say: {x}" for x in (TIME, SIZE)],
        *[f"benchmark.md does not say: {x}" for x in (TIME, SIZE)],
        *[f"README does not say: {x}" for x in (EQUAL, NOSPEED)],
        f"benchmark.md does not say: {ONE}",
        "README does not show the migration list `[1, 2]`",
    ]


def test_the_size_and_no_speed_notes_are_required() -> None:
    script = load()
    assert script.time_problems(README_NOTE, BENCH) == []
    assert script.time_problems(README_NOTE.replace(SIZE, "x"), BENCH) == [
        f"README does not say: {SIZE}"
    ]
    assert script.time_problems(README_NOTE.replace(NOSPEED, "x"), BENCH) == [
        f"README does not say: {NOSPEED}"
    ]
    assert script.time_problems("", BENCH) == [
        f"README does not say: {x}" for x in (TIME, SIZE, EQUAL, NOSPEED)
    ]


def test_the_readme_may_not_quote_a_time_ratio_number() -> None:
    script = load()
    for quote in (
        "The time ratio at that set was about 1.0.",
        "a time ratio below 1.0",
        "the time ratio was 2",
    ):
        found = script.time_problems(f"{README_NOTE} {quote}", BENCH)
        assert found == ["README quotes a time ratio number"], quote
    plain = f"{README_NOTE} Quote the row ratio, not a time ratio. 10.7"
    assert script.time_problems(plain, BENCH) == []


def test_the_benchmark_time_note_matches_its_table_cell() -> None:
    script = load()
    assert script.time_problems(README_NOTE, BENCH.replace("| 1.0 |", "| 1.1 |")) == [
        "benchmark.md does not say: The time ratio at that set was about 1.1"
    ]
    assert script.time_problems(README_NOTE, BENCH.replace(ONE, "x")) == [
        f"benchmark.md does not say: {ONE}"
    ]
    no_row = BENCH.replace(TABLE, "")
    assert script.time_problems(README_NOTE, no_row) == [
        "benchmark.md has no time ratio for ('medium', 12)"
    ]


def test_a_range_or_a_trend_is_refused() -> None:
    script = load()
    for claim in (
        "between 1.0 and 3.3 times as long",
        "between 1 and 3 across the six sets",
    ):
        found = script.time_problems(f"{README_NOTE} {claim}", BENCH)
        assert found[0] == "README claims a range for the time ratio"
        spaced = claim.replace(" ", "\n").upper()
        found = script.time_problems(f"{README_NOTE} {spaced}", BENCH)
        assert found[0] == "README claims a range for the time ratio"
        assert script.time_problems(README_NOTE, f"{BENCH} {claim}") == [
            "benchmark.md claims a range for the time ratio"
        ]
    for trend in (" larger for the larger sets", " Larger for the\nlarger sets"):
        grows = script.time_problems(README_NOTE + trend, BENCH)
        assert grows == ["README says the time ratio grows with the data"]


def test_missing_table_row_is_reported() -> None:
    script = load()
    found = script.compare(FRESH, "", "", [])
    assert found[0] == "benchmark.md has no row for ('medium', 12)"


def test_usage_error() -> None:
    assert load().main([]) == 2


def test_scratch_dir_uses_the_env_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = load()
    monkeypatch.setenv("TZ_SCRATCH", str(tmp_path))
    assert script.scratch_dir() is None
    (tmp_path / "tmp").mkdir()
    assert script.scratch_dir() == str(tmp_path / "tmp")


def test_scratch_dir_falls_back_without_the_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TZ_SCRATCH", raising=False)
    assert load().scratch_dir() is None
    monkeypatch.setenv("TZ_SCRATCH", "")
    assert load().scratch_dir() is None


def test_fresh_ratios_work_folder_is_inside_the_scratch_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = load()
    (tmp_path / "tmp").mkdir()
    monkeypatch.setenv("TZ_SCRATCH", str(tmp_path))
    seen: list[str] = []
    real = script.tempfile.TemporaryDirectory

    def spy(*, dir: str | None = None) -> object:
        seen.append(str(dir))
        return real(dir=dir)

    monkeypatch.setattr(script.tempfile, "TemporaryDirectory", spy)
    assert script.fresh_ratios([]) == {}
    assert seen == [str(tmp_path / "tmp")]


PHRASE_ARGS = ([78, 96, 130], 382, 304, "2025-03", "123.45", 17, 190, 0, 3)


def test_phrases_are_exact_sentences() -> None:
    script = load()
    assert script.phrases(*PHRASE_ARGS) == [
        "The demo loads 304 journal lines in 3 batches (78, 96, 130)",
        "After a forced reload RAW holds 382 rows and CORE keeps 304",
        "leaves 2025-03 out of balance by 123.45",
        "The plan has 17 steps and 190 statements",
        "not counting the `USE ROLE` line and the `USE SECONDARY ROLES NONE` line "
        "at the start of each step, and not counting the preflight, usage and "
        "teardown sections",
        "A second COPY loads no file",
        "the `created_by` column as three roles see it",
    ]
    more = script.phrases([1], 2, 1, "p", "0.00", 1, 1, 2, 4)
    assert "A second COPY loads 2 files" in more
    assert "the `created_by` column as four roles see it" in more


def test_matching_phrases_give_no_problem() -> None:
    script = load()
    wanted = script.phrases(*PHRASE_ARGS)
    assert script.missing(" ".join(wanted), wanted) == []


def test_each_wrong_demo_number_is_reported() -> None:
    script = load()
    wanted = script.phrases(*PHRASE_ARGS)
    readme = " ".join(wanted)
    for old, new in [
        ("304 journal", "305 journal"),
        ("382", "383"),
        ("123.45", "123.46"),
        ("190", "191"),
        ("loads no file", "loads 1 files"),
        ("as three roles", "as four roles"),
    ]:
        found = script.missing(readme.replace(old, new), wanted)
        assert len(found) >= 1
        assert all(line.startswith("README does not say: ") for line in found)
    assert script.missing("", wanted) == [f"README does not say: {p}" for p in wanted]


def test_the_readme_says_the_fresh_demo_and_proof_numbers() -> None:
    script = load()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert script.missing(readme, script.fresh_phrases()) == []


def test_about_equal_must_match_the_table_cell() -> None:
    script = load()
    for cell in ("3.0", "0.8", "1.2", "n/a"):
        bench = BENCH.replace("| 1.0 |", f"| {cell} |").replace(
            "about 1.0 (", f"about {cell} ("
        )
        assert script.time_problems(README_NOTE, bench) == [
            f"README says the timings were about equal, but the time ratio is {cell}"
        ], cell
    assert script.EQUAL_BAND == (0.9, 1.1)
    for cell in ("0.9", "1.1"):
        bench = BENCH.replace("| 1.0 |", f"| {cell} |").replace(
            "about 1.0 (", f"about {cell} ("
        )
        assert script.time_problems(README_NOTE, bench) == [], cell
    away = BENCH.replace("| 1.0 |", "| 3.0 |").replace("about 1.0 (", "about 3.0 (")
    without = README_NOTE.replace(EQUAL, "x")
    assert script.time_problems(without, away) == [f"README does not say: {EQUAL}"]


def test_a_time_ratio_number_is_caught_in_any_case_and_across_lines() -> None:
    script = load()
    for quote in (
        "Time ratio was 1.0.",
        "TIME RATIO: 2",
        "the time\nratio was 1.0",
        "the time ratio\nwas 1.0",
    ):
        found = script.time_problems(f"{README_NOTE} {quote}", BENCH)
        assert found == ["README quotes a time ratio number"], quote


def test_speed_claims_are_refused_but_row_ratios_are_allowed() -> None:
    script = load()
    for claim in (
        "1.0 times as long",
        "merge was 3 times faster",
        "3 Times Slower",
        "2 times\nquicker",
    ):
        found = script.time_problems(f"{README_NOTE} {claim}", BENCH)
        assert found == ["README makes a speed claim"], claim
    rows = f"{README_NOTE} reads 10.7 times as many input rows"
    assert script.time_problems(rows, BENCH) == []
