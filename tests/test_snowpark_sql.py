import importlib
import inspect
import re
from pathlib import Path

from ledgersnow.sqlcheck import check_file, split_statements

ROOT = Path(__file__).resolve().parent.parent
REGISTER = ROOT / "sql" / "snowpark" / "register.sql"
SNOW = ROOT / "src" / "ledgersnow" / "snow"
HEAD = re.compile(
    r"CREATE OR REPLACE (PROCEDURE|FUNCTION) (\S+?)\(([^)]*)\)", re.IGNORECASE
)
IMPORTS = re.compile(r"IMPORTS = \('@[\w.]+/([\w.]+)'\)")
HANDLER = re.compile(r"HANDLER = '(\w+)\.(\w+)'")


def statements() -> list[str]:
    return split_statements(REGISTER.read_text(encoding="utf-8"))


def test_register_file_passes_the_text_check() -> None:
    assert check_file(REGISTER) == []


def test_register_names_real_files_and_handlers() -> None:
    found = statements()
    assert len(found) == 2
    kinds = []
    for text in found:
        head = HEAD.search(text)
        imports = IMPORTS.search(text)
        handler = HANDLER.search(text)
        assert head and imports and handler
        kinds.append(head.group(1).upper())
        module_name, function_name = handler.groups()
        assert imports.group(1) == f"{module_name}.py"
        assert (SNOW / imports.group(1)).is_file()
        module = importlib.import_module(f"ledgersnow.snow.{module_name}")
        function = getattr(module, function_name)
        sql_args = len([a for a in head.group(3).split(",") if a.strip()])
        python_args = len(inspect.signature(function).parameters)
        extra = 1 if head.group(1).upper() == "PROCEDURE" else 0
        assert python_args == sql_args + extra
    assert kinds == ["PROCEDURE", "FUNCTION"]


def test_handlers_import_no_snowflake_at_module_level() -> None:
    paths = sorted(SNOW.glob("*.py"))
    assert len(paths) >= 3
    for path in paths:
        text = path.read_text(encoding="utf-8")
        top = [
            line
            for line in text.splitlines()
            if line.startswith(("import snowflake", "from snowflake"))
        ]
        assert top == [], path.name
