import importlib.metadata
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import duckdb
import pytest

import ledgersnow
from ledgersnow.migrate import apply, load_migrations

ROOT = Path(__file__).resolve().parent.parent
COMMIT = re.compile(r"[0-9a-f]{40}")


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def public_docs() -> list[Path]:
    docs = [ROOT / n for n in ["README.md", "DATA.md", "SECURITY.md", "CHANGELOG.md"]]
    docs += [ROOT / "THIRD_PARTY_NOTICES.md"]
    docs += sorted((ROOT / "docs").rglob("*.md"))
    return docs


def pyproject() -> dict[str, object]:
    return tomllib.loads(read("pyproject.toml"))


def test_license_fields() -> None:
    project = pyproject()["project"]
    assert isinstance(project, dict)
    assert project["license"] == "LicenseRef-Proprietary"
    assert project["license-files"] == ["LICENSE"]
    assert not any("License ::" in c for c in project.get("classifiers", []))


def test_license_file_first_line() -> None:
    assert read("LICENSE").splitlines()[0] == (
        "Copyright (c) 2026 Mehmet Tuzunkan. All rights reserved."
    )


def test_synthbiz_pin_matches_data_md_and_install() -> None:
    project = pyproject()["project"]
    assert isinstance(project, dict)
    pins = [d for d in project["dependencies"] if d.startswith("synthbiz")]
    assert len(pins) == 1
    commits = COMMIT.findall(pins[0])
    assert len(commits) == 1
    data = read("DATA.md")
    assert set(COMMIT.findall(data)) == {commits[0]}
    assert "tag v0.3.0" in data
    raw = importlib.metadata.distribution("synthbiz").read_text("direct_url.json")
    if raw is None:
        pytest.skip("synthbiz was not installed from a git url")
    assert json.loads(raw)["vcs_info"]["commit_id"] == commits[0]


def test_dependency_pins_match_installed() -> None:
    project = pyproject()["project"]
    assert isinstance(project, dict)
    checked = 0
    for dep in project["dependencies"]:
        if "==" in dep:
            name, pin = dep.split("==")
            assert importlib.metadata.version(name) == pin
            checked += 1
    assert checked == 2


def test_proof_extra_pin_matches_installed_and_notices() -> None:
    project = pyproject()["project"]
    assert isinstance(project, dict)
    pins = project["optional-dependencies"]["proof"]
    assert len(pins) == 1
    name, pin = pins[0].split("==")
    assert name == "snowflake-connector-python"
    assert importlib.metadata.version(name) == pin
    notices = read("THIRD_PARTY_NOTICES.md")
    assert f"{name} {pin}: Apache-2.0" in notices
    assert name in read("scripts/list_licenses.py")
    declared = importlib.metadata.metadata(name)["License"]
    assert declared == "Apache-2.0"


def test_version_matches_package() -> None:
    assert ledgersnow.__version__ == "0.1.0"


def test_version_matches_newest_changelog_heading() -> None:
    headings = re.findall(r"^## (\d+\.\d+\.\d+)$", read("CHANGELOG.md"), re.MULTILINE)
    assert headings
    assert headings[0] == ledgersnow.__version__


def test_readme_first_section_states_nothing_ran_on_snowflake() -> None:
    first = read("README.md").split("\n## ")[0]
    assert "nothing has run on Snowflake yet" in first


def test_readme_has_license_and_disclaimer() -> None:
    text = read("README.md")
    assert "## License" in text
    assert (
        "All rights reserved. You may view the code and run it to evaluate it." in text
    )
    assert (
        "Decision support only. Not legal, tax, accounting or assurance advice." in text
    )


def test_readme_links_exist() -> None:
    links = re.findall(r"\]\(([^)#]+)\)", read("README.md"))
    local = [x for x in links if not x.startswith("http")]
    assert len(local) >= 4
    for link in local:
        assert (ROOT / link).exists(), link


def test_docs_links_exist() -> None:
    checked = 0
    for doc in public_docs():
        for link in re.findall(r"\]\(([^)#]+)\)", doc.read_text(encoding="utf-8")):
            if link.startswith("http"):
                continue
            assert (doc.parent / link).exists(), (doc.name, link)
            checked += 1
    assert checked >= 8


def test_make_targets_named_in_readme_exist() -> None:
    makefile = read("Makefile")
    targets = set(re.findall(r"`make (\w+)`", read("README.md")))
    assert targets == {"setup", "check", "demo"}
    for target in targets:
        assert re.search(rf"^{target}:", makefile, re.MULTILINE), target


def test_readme_command_prints_all_versions() -> None:
    text = read("README.md")
    match = re.search(r"```\n(\.venv/bin/python -c \".*\")\n```", text)
    assert match is not None
    code = re.search(r'-c "(.*)"$', match.group(1))
    assert code is not None
    result = subprocess.run(
        [sys.executable, "-c", code.group(1)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]\n"


def test_migrations_apply_as_the_readme_says() -> None:
    conn = duckdb.connect()
    assert apply(conn, load_migrations(ROOT / "sql" / "migrations")) == [
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
    ]


def test_no_future_tense_in_public_docs() -> None:
    for doc in public_docs():
        text = doc.read_text(encoding="utf-8")
        assert re.search(r"\bwill\b", text, re.IGNORECASE) is None, doc.name


def test_spec_status_line_names_the_built_step() -> None:
    first = read("docs/spec.md").splitlines()[2]
    assert first.startswith("Status: the scaffold, schema, migration runner")
    assert "Nothing has run on Snowflake." in first


def test_workflow_matches_make_check() -> None:
    workflow = read(".github/workflows/ci.yml")
    steps = re.findall(r"run: make (\w+)", workflow)
    check_line = re.search(r"^check:(.*)$", read("Makefile"), re.MULTILINE)
    assert check_line is not None
    assert [s for s in steps if s != "setup"] == check_line.group(1).split()


def test_every_job_has_timeout_and_runs_on_ubuntu() -> None:
    workflow = read(".github/workflows/ci.yml")
    jobs = re.findall(r"^  (\w+):\n    name:", workflow, re.MULTILINE)
    assert jobs == ["test", "ci"]
    assert workflow.count("timeout-minutes:") == len(jobs)
    runners = re.findall(r"runs-on: (.*)", workflow)
    assert runners == ["ubuntu-latest"] * len(jobs)
    assert "private" not in workflow
    assert "self-hosted" not in workflow


def test_codeql_job_runs_on_ubuntu() -> None:
    workflow = read(".github/workflows/codeql.yml")
    assert re.findall(r"runs-on: (.*)", workflow) == ["ubuntu-latest"]
    assert "private" not in workflow
    assert "schedule:" not in workflow
    assert "timeout-minutes: 30" in workflow
    assert "persist-credentials: false" in workflow
    for line in re.findall(r"uses: (.*)", workflow):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v[\d.]+", line), line


def test_no_dependabot_file() -> None:
    assert not (ROOT / ".github" / "dependabot.yml").exists()
