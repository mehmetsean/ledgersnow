import re
import subprocess
import sys
from pathlib import Path

import pytest

from ledgersnow.proof import evidence, plan, run
from ledgersnow.proof.names import DEV_ROLES, make_names

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "proof.md").read_text(encoding="utf-8")
NAMES = make_names("0A1B2C3D")


def table(header: str) -> list[list[str]]:
    lines = DOC.splitlines()
    start = lines.index(header)
    width = header.count("|") - 1
    assert lines[start + 1].replace("-", "").replace("|", "").replace(" ", "") == ""
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == width, line
        rows.append(cells)
    assert rows
    return rows


@pytest.fixture(scope="module")
def steps(tmp_path_factory: pytest.TempPathFactory) -> list[plan.Step]:
    work = tmp_path_factory.mktemp("proof_doc")
    data = plan.prepare_data(work, parquet=True, folder="<DATA_DIR>")
    return plan.build_steps(NAMES, data, "<PACKAGE_DIR>")


def test_step_table_matches_the_plan(steps: list[plan.Step]) -> None:
    rows = table("| Step | Role | What it shows |")
    assert [r[0] for r in rows] == [s.name for s in steps]
    for row, step in zip(rows, steps, strict=True):
        want = "ACCOUNTADMIN" if step.role == plan.ACCOUNT_ROLE else "run role"
        assert row[1] == want, row


def test_every_step_is_marked_conditional_in_the_doc_only_if_it_is(
    steps: list[plan.Step],
) -> None:
    rows = {r[0]: r[2] for r in table("| Step | Role | What it shows |")}
    for step in steps:
        has_note = "Runs only if" in rows[step.name]
        assert has_note == bool(step.when_failed), step.name
        if step.when_failed:
            before = [x.name for x in steps][
                [x.name for x in steps].index(step.name) - 1
            ]
            assert before == step.when_failed
            assert "the step above" in rows[step.name]


def test_variable_table_matches_the_runner() -> None:
    rows = table("| Variable | Meaning |")
    found = {r[0].strip("`") for r in rows}
    want = set(run.ENV_REQUIRED) | {
        run.ENV_PASSWORD,
        run.ENV_KEY_PATH,
        run.ENV_PASSPHRASE,
    }
    assert found == want
    assert len(rows) == len(found)


def test_file_table_matches_the_writer() -> None:
    rows = table("| File | Content |")
    assert [r[0].strip("`") for r in rows] == list(evidence.FILE_NAMES)


def test_every_flag_in_the_doc_exists() -> None:
    parser = run.build_parser()
    known = {o for a in parser._actions for o in a.option_strings} - {"-h", "--help"}
    found = set(re.findall(r"`(--[a-z-]+)", DOC))
    for line in DOC.splitlines():
        if "ledgersnow.proof.run" in line:
            found |= set(re.findall(r"(?<=\s)(--[a-z-]+)", line))
    assert known == found


def test_numbers_in_the_doc_match_the_constants() -> None:
    assert f"a {plan.QUOTA} credit quota" in DOC
    assert f"{plan.WAIT_TASK} seconds after `EXECUTE TASK`" in DOC
    assert f"{plan.WAIT_TRAVEL} seconds between two inserts" in DOC
    assert f"as of {plan.TRAVEL_OFFSET} seconds ago" in DOC
    assert f"`rows_{plan.TRAVEL_OFFSET}_seconds_ago` is 1" in DOC
    assert f"at most {evidence.MAX_ROWS} rows" in DOC
    assert f"{len(evidence.SCREENSHOTS)} screens" not in DOC
    assert "Seven screens" in DOC and len(evidence.SCREENSHOTS) == 7
    assert f"{len(DEV_ROLES)} roles" not in DOC
    assert "eight roles" in DOC and len(DEV_ROLES) == 8
    assert "two clones" in DOC
    assert {NAMES.clone, NAMES.clone_past} <= set(NAMES.every_name())


def test_privileges_in_the_doc_match_the_plan() -> None:
    granted = set()
    for statement in plan.account_grants(NAMES):
        found = re.match(r"GRANT (.+) ON ACCOUNT", statement)
        assert found is not None
        granted.add(found.group(1))
    line = next(x for x in DOC.splitlines() if x.startswith("The account privileges"))
    listed = set(re.findall(r"`([A-Z ]+)`", line.split(". ")[0]))
    assert granted == listed
    assert len(granted) == 6


def test_placeholders_in_the_doc_are_the_scrub_labels() -> None:
    config = run.read_config(
        {
            "LEDGERSNOW_ACCOUNT": "a1.b",
            "LEDGERSNOW_USER": "u",
            "LEDGERSNOW_ROLE": "ACCOUNTADMIN",
            "LEDGERSNOW_REGION": "r",
            "LEDGERSNOW_PRIVATE_KEY_PATH": "/k.p8",
            "LEDGERSNOW_PRIVATE_KEY_PASSPHRASE": "pp",
        }
    )
    scrub = run.scrubber(config, {"<DATA_DIR>": "/x", "<PACKAGE_DIR>": "/y"})
    labels = set(scrub.labels)
    line = next(x for x in DOC.splitlines() if x.startswith("The account, user"))
    assert set(re.findall(r"`(<[A-Z_]+>)`", line)) == labels


def test_exit_codes_in_the_doc_match_the_runner() -> None:
    line = next(x for x in DOC.splitlines() if x.startswith("Exit codes:"))
    assert re.findall(r"(\d+) (?:when|for)", line) == ["0", "1", "2", "130"]


def test_the_documented_dry_run_command_works() -> None:
    match = re.search(
        r"```\n\.venv/bin/python (-m ledgersnow\.proof\.run --dry-run [^\n]*)\n```", DOC
    )
    assert match is not None
    result = subprocess.run(
        [sys.executable, *match.group(1).split()],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin"},
    )
    assert result.returncode == 0, result.stderr
    assert "-- token 0A1B2C3D" in result.stdout


def test_the_doc_names_files_that_exist() -> None:
    for path in re.findall(r"`((?:sql|src|tests)/[A-Za-z0-9_./-]+)`", DOC):
        assert (ROOT / path).exists(), path
    for name in ("sqlcheck.py", "names.py", "plan.py", "credits.toml"):
        assert name in DOC


def test_the_readme_describes_what_a_run_creates() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert (
        "one database, two clones, one warehouse, one resource monitor and nine roles"
        in text
    )
    assert len(NAMES.every_name()) == 1 + 2 + 1 + 1 + (len(DEV_ROLES) + 1)
    assert "17 steps" in text


def test_the_doc_says_serverless_task_credits_are_not_counted() -> None:
    flat = " ".join(DOC.split())
    assert (
        flat.count("serverless task credits") + flat.count("Serverless task credits")
        >= 2
    )
    assert "outside the resource monitor and outside this estimate" in flat
