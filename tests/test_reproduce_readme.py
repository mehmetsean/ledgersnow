import importlib.util
from pathlib import Path
from types import ModuleType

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
