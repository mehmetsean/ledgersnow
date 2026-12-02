import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from hatchling.builders.wheel import WheelBuilder

from ledgersnow import resources

ROOT = Path(__file__).resolve().parent.parent
CHECK = """
import sys
sys.path.insert(0, sys.argv[1])
from ledgersnow import credits, warehouse
base = sys.argv[1] + "/ledgersnow/data"
assert str(warehouse.SQL_DIR).startswith(base), warehouse.SQL_DIR
assert str(credits.DEFAULT_PATH).startswith(base), credits.DEFAULT_PATH
assert "XSMALL" in credits.load_rates()[0]
assert "MERGE" in warehouse._task_sql("CORE.task_merge_journal_lines")
print("ok")
"""


@pytest.mark.slow
def test_wheel_ships_the_sql_and_the_rates(tmp_path: Path) -> None:
    built = list(WheelBuilder(str(ROOT)).build(directory=str(tmp_path / "dist")))
    names = zipfile.ZipFile(built[0]).namelist()
    for sql in sorted((ROOT / "sql").rglob("*.sql")):
        assert f"ledgersnow/data/{sql.relative_to(ROOT).as_posix()}" in names
    assert "ledgersnow/data/credits.toml" in names
    site = tmp_path / "site"
    zipfile.ZipFile(built[0]).extractall(site)
    done = subprocess.run(
        [sys.executable, "-c", CHECK, str(site)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ok"


def test_checkout_falls_back_to_the_repo_folder() -> None:
    assert resources.data_dir() == ROOT
    assert (resources.data_dir() / "credits.toml").is_file()


def test_installed_package_uses_its_data_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(resources, "files", lambda name: tmp_path)
    assert resources.data_dir() == tmp_path / "data"
