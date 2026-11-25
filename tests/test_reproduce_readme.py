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


def test_matching_numbers_give_no_problem() -> None:
    script = load()
    readme = "had 10.7 times as many input rows and `[1, 2]`"
    assert script.compare(FRESH, readme, TABLE, [1, 2]) == []


def test_each_wrong_number_is_reported() -> None:
    script = load()
    readme = "had 11.0 times as many input rows"
    found = script.compare(FRESH, readme, TABLE.replace("338", "339"), [1, 2])
    assert found == [
        "benchmark.md row ('medium', 12): expected ['3618', '338', '10.7', '10.8'], "
        "found ['3618', '339', '10.7', '10.8']",
        "README does not say: 10.7 times as many input rows",
        "README does not show the migration list `[1, 2]`",
    ]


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
