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
    "| medium | 12 | 3618 | 338 | 1 | 2 | 1.2 | 10.7 | 10.8 |\n"
)
FRESH = {("medium", 12): (3618, 338, 10.7, 10.8)}
TIME = "a rerun can show the full rebuild as faster than the incremental path"
SIZE = "input size ratio by construction"
ONE = "The time ratio at that set was about 1.0"
OVER = "3618 over 338"
NOTE = f"{TIME} {SIZE} {ONE} {OVER}"


def test_matching_numbers_give_no_problem() -> None:
    script = load()
    readme = f"had 10.7 times as many input rows and `[1, 2]` {NOTE}"
    assert script.compare(FRESH, readme, TABLE + NOTE, [1, 2]) == []


def test_the_headline_number_must_be_in_the_opening() -> None:
    script = load()
    late = (
        "intro\n## What is built\nhad 10.7 times as many input rows and "
        f"`[1, 2]` {NOTE}"
    )
    found = script.compare(FRESH, late, TABLE + NOTE, [1, 2])
    assert found == ["README opening does not say: 10.7 times as many input rows"]


def test_the_opening_may_have_its_own_sections() -> None:
    script = load()
    early = (
        "intro\n## The result\nhad 10.7 times as many input rows\n"
        f"## What is built\n`[1, 2]` {NOTE}"
    )
    assert script.compare(FRESH, early, TABLE + NOTE, [1, 2]) == []


def test_each_wrong_number_is_reported() -> None:
    script = load()
    readme = "had 11.0 times as many input rows"
    found = script.compare(FRESH, readme, TABLE.replace("338", "339"), [1, 2])
    assert found == [
        "benchmark.md row ('medium', 12): expected ['3618', '338', '10.7', '10.8'], "
        "found ['3618', '339', '10.7', '10.8']",
        "README does not say: 10.7 times as many input rows",
        f"README does not say: {OVER}",
        f"benchmark.md does not say: {OVER}",
        *[f"README does not say: {x}" for x in (TIME, SIZE, ONE)],
        *[f"benchmark.md does not say: {x}" for x in (TIME, SIZE, ONE)],
        "README does not show the migration list `[1, 2]`",
    ]


def test_the_size_ratio_and_one_point_zero_notes_are_required() -> None:
    script = load()
    only_time = script.time_problems(TIME, NOTE)
    assert only_time == [
        f"README does not say: {SIZE}",
        f"README does not say: {ONE}",
    ]
    assert script.time_problems(f"{NOTE}".replace(SIZE, "x"), NOTE) == [
        f"README does not say: {SIZE}"
    ]


def test_the_time_ratio_note_is_required_and_a_range_is_refused() -> None:
    script = load()
    assert script.time_problems(NOTE, NOTE) == []
    assert script.time_problems("", NOTE) == [
        f"README does not say: {x}" for x in (TIME, SIZE, ONE)
    ]
    assert script.time_problems(NOTE, "") == [
        f"benchmark.md does not say: {x}" for x in (TIME, SIZE, ONE)
    ]
    for claim in (
        "between 1.0 and 3.3 times as long",
        "between 1 and 3 across the six sets",
    ):
        assert script.time_problems(f"{NOTE} {claim}", NOTE) == [
            "README claims a range for the time ratio"
        ]
        assert script.time_problems(NOTE, f"{NOTE} {claim}") == [
            "benchmark.md claims a range for the time ratio"
        ]
    grows = script.time_problems(NOTE + " larger for the larger sets", NOTE)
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
