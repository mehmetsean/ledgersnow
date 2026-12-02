import ast
import json
import os
import re
import runpy
import signal
import subprocess
import sys
import threading
import types
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

import ledgersnow.snow as snow_package
from ledgersnow.credits import CreditsError
from ledgersnow.proof import run
from ledgersnow.proof.evidence import NO_SCRUB, StepResult
from ledgersnow.proof.names import make_names
from ledgersnow.proof.plan import (
    Step,
    code_only,
    exists_statements,
    teardown_statements,
    usage_statement,
)
from ledgersnow.proof.run import (
    Config,
    ProofError,
    SnowRunner,
    connect_real,
    execute_plan,
    main,
    preflight,
    read_config,
    read_usage,
    render_plan,
    run_step,
    teardown,
)

ROOT = Path(__file__).resolve().parent.parent
PROOF_DIR = ROOT / "src" / "ledgersnow" / "proof"
TOKEN = "0A1B2C3D"
NAMES = make_names(TOKEN)
NOW = datetime(2026, 11, 25, 10, 15, 30, tzinfo=UTC)
ENV = {
    "LEDGERSNOW_ACCOUNT": "xy12345.eu-west-9",
    "LEDGERSNOW_USER": "bob_the_tester",
    "LEDGERSNOW_ROLE": "ACCOUNTADMIN",
    "LEDGERSNOW_REGION": "EU West 9",
    "LEDGERSNOW_PASSWORD": "s3cret-pass-word",
}
PRIVATE = ["xy12345", "bob_the_tester", "EU West 9", "s3cret-pass-word"]


@pytest.fixture(autouse=True)
def fixed_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "new_token", lambda: TOKEN)


class FakeRunner:
    def __init__(
        self,
        *,
        fail: Mapping[str, BaseException] | None = None,
        role: str = "ACCOUNTADMIN",
        shows: Mapping[str, list[tuple[object, ...]]] | None = None,
        wide: str = "",
    ) -> None:
        self.log: list[str] = []
        self.fail = dict(fail or {})
        self.role = role
        self.shows = dict(shows or {})
        self.wide = wide
        self.closed = False

    def run(self, sql: str) -> list[tuple[object, ...]]:
        self.log.append(sql)
        for needle, error in self.fail.items():
            if needle in sql:
                raise error
        if sql == "SELECT CURRENT_ROLE()":
            return [(self.role,)]
        if sql.startswith("SHOW ") and "DYNAMIC" not in sql:
            for key, rows in self.shows.items():
                if sql.startswith(key):
                    return rows
            return []
        if self.wide and self.wide in sql:
            return [(n,) for n in range(60)]
        if "ACCOUNT_USAGE" in sql:
            return [(None, 0)]
        return [(1,)]

    def close(self) -> None:
        self.closed = True


def go(
    argv: list[str],
    runner: FakeRunner,
    tmp_path: Path,
    env: Mapping[str, str] = ENV,
) -> int:
    def connect(config: Config) -> FakeRunner:
        assert config.password == "s3cret-pass-word"
        return runner

    args = [*argv, "--evidence-dir", str(tmp_path / "evidence")]
    return main(args, env=env, connect=connect, now=lambda: NOW)


def evidence_of(tmp_path: Path) -> dict[str, Any]:
    (folder,) = [p for p in (tmp_path / "evidence").iterdir() if p.is_dir()]
    assert folder.name == "20261125T101530Z"
    data: dict[str, Any] = json.loads((folder / "results.json").read_text("utf-8"))
    return data


def test_read_config_valid() -> None:
    config = read_config(ENV)
    assert config == Config(
        "xy12345.eu-west-9",
        "bob_the_tester",
        "ACCOUNTADMIN",
        "EU West 9",
        "s3cret-pass-word",
        None,
        None,
    )
    for secret in ("s3cret-pass-word",):
        assert secret not in repr(config)


def test_read_config_key_pair_and_lower_case_role() -> None:
    env = {k: v for k, v in ENV.items() if k != "LEDGERSNOW_PASSWORD"}
    env["LEDGERSNOW_PRIVATE_KEY_PATH"] = "/keys/a.p8"
    env["LEDGERSNOW_PRIVATE_KEY_PASSPHRASE"] = "pp pp"
    env["LEDGERSNOW_ROLE"] = "accountadmin"
    config = read_config(env)
    assert config.password is None
    assert config.key_path == "/keys/a.p8"
    assert config.passphrase == "pp pp"
    assert config.role == "ACCOUNTADMIN"
    assert "pp pp" not in repr(config) and "a.p8" not in repr(config)


@pytest.mark.parametrize(
    "name",
    [
        "LEDGERSNOW_ACCOUNT",
        "LEDGERSNOW_USER",
        "LEDGERSNOW_ROLE",
        "LEDGERSNOW_REGION",
    ],
)
def test_read_config_names_each_missing_variable(name: str) -> None:
    env = {k: v for k, v in ENV.items() if k != name}
    with pytest.raises(ProofError, match=f"missing environment variables: {name}$"):
        read_config(env)
    env[name] = "   "
    with pytest.raises(ProofError, match=f"missing environment variables: {name}$"):
        read_config(env)


def test_read_config_lists_every_missing_variable_without_values() -> None:
    with pytest.raises(ProofError) as info:
        read_config({"LEDGERSNOW_PASSWORD": "s3cret-pass-word"})
    text = str(info.value)
    assert text == (
        "missing environment variables: LEDGERSNOW_ACCOUNT, LEDGERSNOW_USER, "
        "LEDGERSNOW_ROLE, LEDGERSNOW_REGION"
    )
    assert "s3cret" not in text


def test_read_config_needs_exactly_one_login_kind() -> None:
    both = {**ENV, "LEDGERSNOW_PRIVATE_KEY_PATH": "/k.p8"}
    neither = {k: v for k, v in ENV.items() if k != "LEDGERSNOW_PASSWORD"}
    for env in (both, neither):
        with pytest.raises(
            ProofError,
            match="set exactly one of LEDGERSNOW_PASSWORD and LEDGERSNOW_PRIVATE_KEY_PATH",
        ):
            read_config(env)


def test_read_config_refuses_other_roles() -> None:
    env = {**ENV, "LEDGERSNOW_ROLE": "SYSADMIN"}
    with pytest.raises(
        ProofError,
        match="LEDGERSNOW_ROLE must be ACCOUNTADMIN, the resource monitor step needs it",
    ):
        read_config(env)


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        (
            "LEDGERSNOW_ACCOUNT",
            "a b",
            "LEDGERSNOW_ACCOUNT has characters that are not allowed",
        ),
        (
            "LEDGERSNOW_ACCOUNT",
            "a" * 121,
            "LEDGERSNOW_ACCOUNT has characters that are not allowed",
        ),
        (
            "LEDGERSNOW_USER",
            "a\nb",
            "LEDGERSNOW_USER is too long or has control characters",
        ),
        (
            "LEDGERSNOW_USER",
            "a" * 256,
            "LEDGERSNOW_USER is too long or has control characters",
        ),
        (
            "LEDGERSNOW_REGION",
            "a\x00b",
            "LEDGERSNOW_REGION is too long or has control characters",
        ),
        ("LEDGERSNOW_PASSWORD", "a\tb", "LEDGERSNOW_PASSWORD has control characters"),
    ],
)
def test_read_config_checks_each_value(name: str, value: str, message: str) -> None:
    env = {**ENV, name: value}
    with pytest.raises(ProofError, match=f"^{message}$"):
        read_config(env)


def test_read_config_edges_that_pass() -> None:
    env = {**ENV, "LEDGERSNOW_ACCOUNT": "a" * 120, "LEDGERSNOW_USER": "u" * 255}
    assert len(read_config(env).account) == 120
    assert len(read_config(env).user) == 255


def test_read_config_passphrase_needs_a_key() -> None:
    env = {**ENV, "LEDGERSNOW_PRIVATE_KEY_PASSPHRASE": "x"}
    with pytest.raises(
        ProofError,
        match="LEDGERSNOW_PRIVATE_KEY_PASSPHRASE needs LEDGERSNOW_PRIVATE_KEY_PATH",
    ):
        read_config(env)


@given(
    st.dictionaries(
        st.sampled_from(sorted(ENV) + ["LEDGERSNOW_PRIVATE_KEY_PATH"]),
        st.text(max_size=30),
    )
)
def test_read_config_only_raises_proof_error(env: dict[str, str]) -> None:
    try:
        read_config(env)
    except ProofError:
        pass


def test_dry_run_prints_the_whole_plan(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def never(config: Config) -> FakeRunner:
        raise AssertionError("dry run must not connect")

    code = main(["--dry-run", "--token", TOKEN], env={}, connect=never)
    out = capsys.readouterr()
    assert code == 0
    assert out.err == ""
    lines = out.out.splitlines()
    assert lines[0] == "-- ledgersnow proof dry run: nothing is sent anywhere"
    assert lines[1] == "-- token 0A1B2C3D"
    assert lines[2] == "-- preflight (ACCOUNTADMIN)"
    assert lines[3] == "SELECT CURRENT_ROLE();"
    heads = [x for x in lines if x.startswith("-- step ")]
    assert len(heads) == 17
    assert heads[0] == "-- step resource_monitor (role ACCOUNTADMIN)"
    assert heads[6] == (
        f"-- step dynamic_table_auto (role {NAMES.run_role}, "
        "only if dynamic_table_incremental failed)"
    )
    assert heads[-1] == f"-- step undrop (role {NAMES.run_role})"
    assert lines[-4:] == [f"{s};" for s in exists_statements(NAMES)]
    code_lines = [x for x in lines if not x.startswith("--")]
    joined = "\n".join(lines)
    assert joined.count("EXECUTE TASK CORE.task_ledger_root;") == 1
    assert joined.count("UNDROP TABLE") == 1
    pipe = 1
    assert joined.count("COPY INTO RAW.journal_lines") == 3 + 1 + 1 + pipe
    assert joined.count("COPY INTO RAW.chart_of_accounts") == 1
    assert joined.count("FORCE = TRUE;") == 1
    assert joined.count("PUT 'file://") == 6
    assert "<DATA_DIR>" in joined and "<PACKAGE_DIR>" in joined
    assert "/Users" not in joined and "/var/folders" not in joined
    assert len(code_lines) > 150


def test_dry_run_header_and_teardown_tail(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--dry-run", "--token", TOKEN, "--no-parquet"], env={}) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len([x for x in lines if x.startswith("-- step ")]) == 16
    start = lines.index("-- teardown (ACCOUNTADMIN, runs in a finally block)")
    pair = ["USE ROLE ACCOUNTADMIN;", "USE SECONDARY ROLES NONE;"]
    drops = [t for _, t in teardown_statements(NAMES)]
    assert lines[start + 1 : start + 3] == pair
    assert lines[start + 3 : start + 3 + len(drops)] == [f"{t};" for t in drops]
    assert lines[start - 1] == f"{usage_statement(NAMES)};"
    usage = lines.index("-- usage (ACCOUNTADMIN)")
    assert lines[usage + 1 : start - 1] == pair


def test_dry_run_has_the_reset_after_every_role_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--dry-run", "--token", TOKEN], env={}) == 0
    lines = capsys.readouterr().out.splitlines()
    roles = [i for i, x in enumerate(lines) if x.startswith("USE ROLE ")]
    assert len(roles) == 17 + 4 + 2
    for at in roles:
        assert lines[at + 1] == "USE SECONDARY ROLES NONE;"


def test_dry_run_random_token(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--dry-run"], env={}) == 0
    first = capsys.readouterr().out.splitlines()[1]
    assert re.fullmatch(r"-- token [0-9A-F]{8}", first)


def test_render_plan_marks_conditional_steps() -> None:
    steps = [Step("a", "R1", ("SELECT 1",)), Step("b", "R2", ("SELECT 2",), "a")]
    lines = render_plan(NAMES, steps)
    assert "-- step a (role R1)" in lines
    assert "-- step b (role R2, only if a failed)" in lines
    at = lines.index("-- step b (role R2, only if a failed)")
    assert lines[at + 1 : at + 4] == [
        "USE ROLE R2;",
        "USE SECONDARY ROLES NONE;",
        "SELECT 2;",
    ]


def test_dry_run_has_secondary_roles_off_after_every_step_role(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--dry-run", "--token", TOKEN], env={}) == 0
    lines = capsys.readouterr().out.splitlines()
    heads = [i for i, x in enumerate(lines) if x.startswith("-- step ")]
    assert len(heads) == 17
    for at in heads:
        assert lines[at + 1].startswith("USE ROLE ")
        assert lines[at + 2] == "USE SECONDARY ROLES NONE;"


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["--dry-run", "--yes"],
            "ProofError: --dry-run cannot be combined with --yes or --evidence-dir",
        ),
        (
            ["--dry-run", "--evidence-dir", "x"],
            "ProofError: --dry-run cannot be combined with --yes or --evidence-dir",
        ),
        (["--token", TOKEN], "ProofError: --token is only for --dry-run"),
        (
            ["--dry-run", "--token", "abc"],
            "NamesError: token must be 8 upper case hex digits",
        ),
    ],
)
def test_flag_errors(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv, env={}) == 1
    assert capsys.readouterr().err == f"error: {message}\n"


def test_unknown_flag_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--nope"], env={}) == 1
    capsys.readouterr()
    assert main(["--help"], env={}) == 0
    assert "--dry-run" in capsys.readouterr().out


def test_missing_credentials_stop_before_anything(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    assert go(["--yes"], runner, tmp_path, env={}) == 1
    assert runner.log == []
    assert (
        "missing environment variables: LEDGERSNOW_ACCOUNT" in capsys.readouterr().err
    )
    assert not (tmp_path / "evidence").exists()


def test_without_yes_nothing_connects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner()
    assert go([], runner, tmp_path) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "planned names, nothing exists yet:"
    assert out[-1] == "add --yes to run the proof against the account"
    assert len(out) == 2 + len(NAMES.every_name())
    assert runner.log == [] and not runner.closed
    assert not (tmp_path / "evidence").exists()


def test_full_run_writes_scrubbed_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner(wide="SELECT 1 FROM RAW.nothing")
    assert go(["--yes"], runner, tmp_path) == 0
    out = capsys.readouterr().out
    assert runner.closed
    names = [x for x in out.splitlines() if x.startswith("step ")]
    assert len(names) == 17
    assert "step dynamic_table_auto: skipped" in names
    assert "step undrop: ok" in names
    assert "teardown: ok" in out
    assert "steps ok: 17, steps with an error: 0" in out
    assert runner.log[0] == "SELECT CURRENT_ROLE()"
    assert runner.log[4].startswith("SHOW ROLES LIKE 'LEDGERSNOW_PROOF_")
    drops = [s for s in runner.log if s.startswith("DROP ") and " IF EXISTS " in s]
    assert len(drops) == len(NAMES.every_name())
    assert runner.log[-4].startswith("SHOW DATABASES")
    data = evidence_of(tmp_path)
    steps = data["steps"]
    assert [s["name"] for s in steps][-1] == "teardown"
    assert len(steps) == 18
    statuses = {s["name"]: s["status"] for s in steps}
    assert statuses["dynamic_table_auto"] == "skipped"
    assert list(statuses.values()).count("ok") == 17
    assert data["expected_journal_lines"].keys() == {"2025-01", "2025-02", "2025-03"}
    folder = next((tmp_path / "evidence").iterdir())
    text = "".join(p.read_text("utf-8") for p in folder.iterdir())
    for secret in PRIVATE:
        assert secret.lower() not in text.lower()
    assert "/Users" not in text and "/var/folders" not in text
    assert "<DATA_DIR>" in text and "<PACKAGE_DIR>" in text
    usage = json.loads((folder / "warehouse_usage.json").read_text("utf-8"))
    assert usage["account_usage_rows"] == 0
    assert usage["estimated_credits"] >= 0


def test_a_failed_step_is_recorded_and_the_run_goes_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fail = {"EXECUTE TASK CORE": RuntimeError("no task right for xy12345")}
    runner = FakeRunner(fail=fail)
    assert go(["--yes"], runner, tmp_path) == 0
    out = capsys.readouterr().out
    assert "step change_capture: error" in out
    assert "step undrop: ok" in out
    assert "steps ok: 16, steps with an error: 1" in out
    steps = {s["name"]: s for s in evidence_of(tmp_path)["steps"]}
    capture = steps["change_capture"]
    assert capture["status"] == "error"
    assert capture["error"] == "RuntimeError: no task right for <ACCOUNT>"
    assert capture["statements"][-1]["sql"] == "EXECUTE TASK CORE.task_ledger_root"
    assert steps["teardown"]["status"] == "ok"


def test_dynamic_table_falls_back_to_auto(tmp_path: Path) -> None:
    runner = FakeRunner(
        fail={"REFRESH_MODE = INCREMENTAL": RuntimeError("no incremental")}
    )
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 0
    steps = {s["name"]: s for s in evidence_of(tmp_path)["steps"]}
    assert steps["dynamic_table_incremental"]["status"] == "error"
    assert steps["dynamic_table_auto"]["status"] == "ok"
    created = [s for s in runner.log if "DYNAMIC TABLE" in s and s.startswith("CREATE")]
    assert [("INCREMENTAL" in s, "REFRESH_MODE = AUTO" in s) for s in created] == [
        (True, False),
        (False, True),
    ]


def test_teardown_runs_when_the_run_is_interrupted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner(fail={"EXECUTE TASK CORE": KeyboardInterrupt()})
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 130
    assert runner.closed
    assert any(s.startswith("DROP DATABASE IF EXISTS") for s in runner.log)
    assert runner.log[-1].startswith("SHOW ROLES")
    out = capsys.readouterr().out
    assert "teardown: ok" in out
    assert "the run was interrupted" in out
    assert "drop by hand" not in out
    data = evidence_of(tmp_path)
    names = [s["name"] for s in data["steps"]]
    assert names[-1] == "teardown"
    assert "snowpark" not in names
    assert names.count("change_capture") == 0
    assert data["interrupted"] is True
    assert data["left_behind"] == []


def test_an_interrupt_with_a_failed_teardown_and_reconnect_exits_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Stuck(FakeRunner):
        def run(self, sql: str) -> list[tuple[object, ...]]:
            if sql.startswith("DROP DATABASE"):
                self.log.append(sql)
                raise ConnectionError("lost")
            return super().run(sql)

    calls: list[int] = []

    def connect(config: Config) -> FakeRunner:
        calls.append(1)
        if len(calls) > 1:
            raise OSError("down")
        return Stuck(fail={"EXECUTE TASK CORE": KeyboardInterrupt()})

    assert go_with(connect, tmp_path, ["--yes", "--no-parquet"]) == 2
    assert len(calls) == 2
    out = capsys.readouterr().out
    assert "left behind: could not reconnect: OSError: down" in out
    assert "drop by hand as ACCOUNTADMIN, in this order:" in out
    assert "  DROP DATABASE IF EXISTS" in out
    assert "teardown: error" in out
    data = evidence_of(tmp_path)
    assert data["interrupted"] is True
    assert data["left_behind"] == ["could not reconnect: OSError: down"]


def test_an_interrupt_with_a_failed_teardown_and_a_good_reconnect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = FakeRunner(
        fail={
            "EXECUTE TASK CORE": KeyboardInterrupt(),
            "DROP WAREHOUSE": RuntimeError("busy"),
        }
    )
    second = FakeRunner()
    runners = [first, second]
    code = go_with(lambda c: runners.pop(0), tmp_path, ["--yes", "--no-parquet"])
    assert code == 130
    out = capsys.readouterr().out
    assert "the run was interrupted" in out and "teardown: ok" in out
    steps = evidence_of(tmp_path)["steps"]
    assert steps[-1]["name"] == "teardown_retry"


def test_teardown_reports_what_is_left() -> None:
    shows: dict[str, list[tuple[object, ...]]] = {
        "SHOW ROLES": [("2026-01-01", NAMES.run_role, "x")]
    }
    result, left = teardown(FakeRunner(shows=shows), NAMES, NO_SCRUB)
    assert result.status == "error"
    assert result.error is None
    assert len(left) == 1
    assert left[0].startswith("SHOW ROLES LIKE 'LEDGERSNOW_PROOF_0A1B2C3D%': ")
    assert NAMES.run_role in left[0]
    clean_result, nothing = teardown(FakeRunner(), NAMES, NO_SCRUB)
    assert (clean_result.status, nothing) == ("ok", [])
    assert len(clean_result.statements) == 2 + len(teardown_statements(NAMES)) + 4


def test_teardown_keeps_going_after_errors() -> None:
    runner = FakeRunner(fail={"DROP WAREHOUSE": RuntimeError("busy")})
    result, left = teardown(runner, NAMES, NO_SCRUB)
    assert left == []
    assert result.status == "error"
    assert result.error == "RuntimeError: busy"
    assert any(s.startswith("DROP ROLE IF EXISTS") for s in runner.log)
    broken = FakeRunner(fail={"SHOW ROLES": RuntimeError("down")})
    result, left = teardown(broken, NAMES, NO_SCRUB)
    assert left == ["cannot check SHOW ROLES LIKE 'LEDGERSNOW_PROOF_0A1B2C3D%'"]
    assert result.status == "error"


def test_main_exit_two_and_left_behind_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Sticky(FakeRunner):
        def run(self, sql: str) -> list[tuple[object, ...]]:
            if sql.startswith("SHOW ROLES") and any(
                s.startswith("DROP ROLE") for s in self.log
            ):
                self.log.append(sql)
                return [("2026-01-01", NAMES.run_role)]
            return super().run(sql)

    runner = Sticky()
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 2
    out = capsys.readouterr().out
    assert "left behind: SHOW ROLES LIKE" in out
    assert "teardown: error" in out
    assert evidence_of(tmp_path)["steps"][-1]["status"] == "error"


def test_preflight_wrong_role_stops_everything(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner(role="SYSADMIN")
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 1
    out = capsys.readouterr().out
    assert "preflight: current role is SYSADMIN, not ACCOUNTADMIN" in out
    assert len(runner.log) == 5
    assert runner.closed
    assert not (tmp_path / "evidence").exists()


def test_preflight_existing_name_stops_everything(tmp_path: Path) -> None:
    runner = FakeRunner(shows={"SHOW WAREHOUSES": [(NAMES.warehouse,)]})
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 1
    assert not any(s.startswith(("CREATE", "DROP")) for s in runner.log)
    assert not (tmp_path / "evidence").exists()


def test_preflight_function_messages() -> None:
    assert preflight(FakeRunner(role="x"), NAMES, NO_SCRUB)[0] == (
        "current role is X, not ACCOUNTADMIN"
    )
    found = preflight(
        FakeRunner(shows={"SHOW ROLES": [(NAMES.run_role,)]}), NAMES, NO_SCRUB
    )
    assert found == [
        "a proof name already exists: SHOW ROLES LIKE 'LEDGERSNOW_PROOF_0A1B2C3D%'"
    ]


def test_existing_evidence_folder_stops_before_anything_exists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "evidence" / "20261125T101530Z").mkdir(parents=True)
    runner = FakeRunner()
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 1
    assert runner.log == [] and not runner.closed
    assert "evidence folder already exists: 20261125T101530Z" in capsys.readouterr().err


def test_a_linked_evidence_folder_stops_before_anything_exists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "evidence").symlink_to(tmp_path / "real", target_is_directory=True)
    runner = FakeRunner()
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 1
    assert runner.log == []
    assert "evidence folder is not a plain folder" in capsys.readouterr().err


def test_a_linked_parent_folder_is_allowed(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    runner = FakeRunner()
    where = str(tmp_path / "link" / "e")
    args = ["--yes", "--no-parquet", "--evidence-dir", where]
    assert main(args, env=ENV, connect=lambda c: runner, now=lambda: NOW) == 0
    assert (tmp_path / "real" / "e" / "20261125T101530Z" / "results.json").is_file()


def test_connect_failure_is_a_clean_scrubbed_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(config: Config) -> FakeRunner:
        raise OSError("no route to xy12345 for BOB_THE_TESTER with s3cret-pass-word")

    code = main(["--yes", "--no-parquet"], env=ENV, connect=broken, now=lambda: NOW)
    assert code == 1
    err = capsys.readouterr().err
    assert err == "error: OSError: no route to <ACCOUNT> for <USER> with <SECRET>\n"


def test_a_long_connect_error_is_scrubbed_before_it_is_cut(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(config: Config) -> FakeRunner:
        raise OSError("x" * 478 + "xy12345.eu-west-9")

    main(["--yes", "--no-parquet"], env=ENV, connect=broken, now=lambda: NOW)
    err = capsys.readouterr().err
    assert "xy1" not in err and "eu-" not in err
    assert err.endswith("<ACCOUNT>\n")


def test_left_behind_lines_are_scrubbed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Left(FakeRunner):
        def run(self, sql: str) -> list[tuple[object, ...]]:
            if sql.startswith("SHOW ROLES") and any(
                s.startswith("DROP ROLE") for s in self.log
            ):
                self.log.append(sql)
                return [("2026-01-01", NAMES.run_role + "_xy12345")]
            return super().run(sql)

    assert go(["--yes", "--no-parquet"], Left(), tmp_path) == 2
    out = capsys.readouterr().out
    assert "xy12345" not in out.lower()
    assert (
        f"left behind: SHOW ROLES LIKE 'LEDGERSNOW_PROOF_0A1B2C3D%': ('2026-01-01', '{NAMES.run_role}_<ACCOUNT>')"
        in out
    )


def test_other_names_with_a_similar_prefix_are_not_counted() -> None:
    odd = "LEDGERSNOWXPROOFX0A1B2C3D_RUN"
    shows: dict[str, list[tuple[object, ...]]] = {"SHOW ROLES": [("2026", odd)]}
    assert preflight(FakeRunner(shows=shows), NAMES, NO_SCRUB) == []
    result, left = teardown(FakeRunner(shows=shows), NAMES, NO_SCRUB)
    assert left == [] and result.status == "ok"


class Killer(FakeRunner):
    def __init__(self, number: int, needle: str) -> None:
        super().__init__()
        self.number = number
        self.needle = needle
        self.fired = False

    def run(self, sql: str) -> list[tuple[object, ...]]:
        if self.needle in sql and not self.fired:
            self.fired = True
            os.kill(os.getpid(), self.number)
        return super().run(sql)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP])
def test_stop_signals_run_the_teardown(number: int, tmp_path: Path) -> None:
    watched = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    before = {n: signal.getsignal(n) for n in watched}
    runner = Killer(number, "EXECUTE TASK CORE")
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 130
    assert runner.closed
    assert any(s.startswith("DROP DATABASE IF EXISTS") for s in runner.log)
    assert runner.log[-1].startswith("SHOW ROLES")
    assert evidence_of(tmp_path)["steps"][-1]["name"] == "teardown"
    assert {n: signal.getsignal(n) for n in watched} == before


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_signal_during_teardown_is_ignored(number: int, tmp_path: Path) -> None:
    runner = Killer(number, "DROP WAREHOUSE")
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 0
    assert runner.fired
    assert runner.log[-1].startswith("SHOW ROLES")
    assert any(s.startswith("DROP ROLE IF EXISTS") for s in runner.log)


class Dying(FakeRunner):
    def __init__(self) -> None:
        super().__init__()
        self.dead = False

    def run(self, sql: str) -> list[tuple[object, ...]]:
        if "WAREHOUSE_METERING_HISTORY" in sql:
            self.dead = True
        if self.dead:
            self.log.append(sql)
            raise ConnectionError("lost xy12345")
        return super().run(sql)


def go_with(
    connect: Callable[[Config], FakeRunner], tmp_path: Path, argv: list[str]
) -> int:
    args = [*argv, "--evidence-dir", str(tmp_path / "evidence")]
    return main(args, env=ENV, connect=connect, now=lambda: NOW)


def test_a_dead_connection_gets_one_reconnect_for_the_teardown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = Dying(), FakeRunner()
    runners = [first, second]
    code = go_with(lambda c: runners.pop(0), tmp_path, ["--yes", "--no-parquet"])
    assert code == 0
    assert runners == [] and first.closed and second.closed
    assert any(s.startswith("DROP DATABASE IF EXISTS") for s in second.log)
    out = capsys.readouterr().out
    assert "teardown: ok" in out and "left behind" not in out
    steps = evidence_of(tmp_path)["steps"]
    assert [(s["name"], s["status"]) for s in steps[-2:]] == [
        ("teardown", "error"),
        ("teardown_retry", "ok"),
    ]
    assert steps[-2]["error"].startswith("ConnectionError: lost <ACCOUNT>")


def test_when_the_reconnect_fails_the_drop_statements_are_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[int] = []

    def connect(config: Config) -> FakeRunner:
        calls.append(1)
        if len(calls) > 1:
            raise OSError("down xy12345")
        return Dying()

    assert go_with(connect, tmp_path, ["--yes", "--no-parquet"]) == 2
    assert len(calls) == 2
    out = capsys.readouterr().out
    assert "xy12345" not in out.lower()
    assert "left behind: could not reconnect: OSError: down <ACCOUNT>" in out
    assert "left behind: cannot check SHOW ROLES" in out
    assert "drop by hand as ACCOUNTADMIN, in this order:" in out
    lines = out.splitlines()
    start = lines.index("drop by hand as ACCOUNTADMIN, in this order:")
    drops = [f"  {t};" for _, t in teardown_statements(NAMES)]
    assert lines[start + 1 : start + 1 + len(drops)] == drops
    assert lines[-1] == "teardown: error"
    steps = evidence_of(tmp_path)["steps"]
    assert steps[-1]["status"] == "error"
    assert [s["name"] for s in steps].count("teardown") == 1
    assert "teardown_retry" not in [s["name"] for s in steps]


def full_disk(*args: object) -> Path:
    raise OSError("disk full")


def test_a_failed_save_still_shows_left_behind_and_returns_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run, "save", full_disk)
    calls: list[int] = []

    def connect(config: Config) -> FakeRunner:
        calls.append(1)
        if len(calls) > 1:
            raise OSError("down")
        return Dying()

    assert go_with(connect, tmp_path, ["--yes", "--no-parquet"]) == 2
    out = capsys.readouterr().out.splitlines()
    assert "evidence not written: OSError" in out
    assert any(x.startswith("left behind: ") for x in out)
    at = out.index("drop by hand as ACCOUNTADMIN, in this order:")
    assert at < out.index("evidence not written: OSError")
    assert out[-1] == "teardown: error"


def test_a_failed_save_after_a_clean_teardown_returns_1(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run, "save", full_disk)
    assert go(["--yes", "--no-parquet"], FakeRunner(), tmp_path) == 1
    out = capsys.readouterr().out
    assert "evidence not written: OSError" in out
    assert "teardown: ok" in out


def test_signal_helpers_do_nothing_outside_the_main_thread() -> None:
    errors: list[BaseException] = []

    def work() -> None:
        try:
            with run.stop_as_interrupt():
                run.hold_signals()
        except BaseException as err:
            errors.append(err)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(timeout=10)
    assert errors == []


def test_a_failing_close_is_ignored() -> None:
    class Bad(FakeRunner):
        def close(self) -> None:
            raise OSError("gone")

    run.close_quietly(Bad())


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_the_module_runs_as_a_script(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["run", "--dry-run", "--token", TOKEN])
    with pytest.raises(SystemExit) as info:
        runpy.run_module("ledgersnow.proof.run", run_name="__main__")
    assert info.value.code == 0
    assert "-- token 0A1B2C3D" in capsys.readouterr().out


def test_a_clean_run_prints_no_drop_statements(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert go(["--yes", "--no-parquet"], FakeRunner(), tmp_path) == 0
    assert "drop by hand" not in capsys.readouterr().out


def test_a_failed_database_step_skips_every_later_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner(
        fail={f"CREATE DATABASE {NAMES.database}": RuntimeError("no right")}
    )
    assert go(["--yes"], runner, tmp_path) == 0
    steps = {s["name"]: s["status"] for s in evidence_of(tmp_path)["steps"]}
    assert steps["resource_monitor"] == steps["run_role"] == "ok"
    assert steps["warehouse"] == "ok"
    assert steps["database"] == "error"
    later = [n for n in steps if n not in ("database", "teardown")][3:]
    assert len(later) == 13
    assert {steps[n] for n in later} == {"skipped"}
    assert steps["teardown"] == "ok"
    assert not any("SYSTEM$WAIT" in s or "COPY INTO" in s for s in runner.log)
    assert "step undrop: skipped" in capsys.readouterr().out


def test_run_step_records_roles_rows_and_the_failing_statement() -> None:
    runner = FakeRunner(wide="BIG", fail={"BOOM": RuntimeError("bad\nthing")})
    step = Step("demo", "SOME_ROLE", ("SELECT 1", "SELECT BIG", "BOOM", "SELECT 2"))
    result = run_step(runner, step)
    assert result.status == "error"
    assert result.error == "RuntimeError: bad\nthing"
    assert [s.sql for s in result.statements] == [
        "USE ROLE SOME_ROLE",
        "USE SECONDARY ROLES NONE",
        "SELECT 1",
        "SELECT BIG",
        "BOOM",
    ]
    big = result.statements[3]
    assert big.row_count == 60
    assert len(big.rows) == 50
    assert result.statements[4].row_count == 0
    assert "SELECT 2" not in runner.log


def test_run_step_ok_and_role_failure() -> None:
    ok = run_step(FakeRunner(), Step("a", "R", ("SELECT 1",)))
    assert (ok.status, ok.error, len(ok.statements)) == ("ok", None, 3)
    bad = run_step(
        FakeRunner(fail={"USE ROLE": RuntimeError("no role")}),
        Step("a", "R", ("SELECT 1",)),
    )
    assert bad.status == "error"
    assert [s.sql for s in bad.statements] == ["USE ROLE R"]


def test_run_step_turns_secondary_roles_off_right_after_the_role() -> None:
    runner = FakeRunner()
    run_step(runner, Step("a", "R", ("SELECT 1",)))
    assert runner.log == ["USE ROLE R", "USE SECONDARY ROLES NONE", "SELECT 1"]


def test_a_failed_secondary_roles_statement_stops_the_step() -> None:
    runner = FakeRunner(fail={"SECONDARY": RuntimeError("no")})
    result = run_step(runner, Step("a", "R", ("SELECT 1",)))
    assert result.status == "error"
    assert "SELECT 1" not in runner.log


def test_execute_plan_conditional_steps(capsys: pytest.CaptureFixture[str]) -> None:
    steps = [
        Step("first", "R", ("OK",)),
        Step("retry", "R", ("RETRY",), "first"),
        Step("second", "R", ("BOOM",)),
        Step("retry_two", "R", ("RETRY2",), "second"),
        Step("retry_three", "R", ("RETRY3",), "missing"),
    ]
    results: list[StepResult] = []
    runner = FakeRunner(fail={"BOOM": RuntimeError("x")})
    execute_plan(runner, steps, results)
    assert [(r.name, r.status) for r in results] == [
        ("first", "ok"),
        ("retry", "skipped"),
        ("second", "error"),
        ("retry_two", "ok"),
        ("retry_three", "skipped"),
    ]
    assert "RETRY" not in runner.log and "RETRY2" in runner.log
    assert "step retry: skipped" in capsys.readouterr().out


def test_execute_plan_skips_everything_after_a_failed_database_step() -> None:
    steps = [
        Step("account", "R", ("OK",)),
        Step("database", "R", ("BOOM",)),
        Step("later", "R", ("LATER", "SELECT SYSTEM$WAIT(60)")),
        Step("retry", "R", ("RETRY",), "database"),
    ]
    results: list[StepResult] = []
    runner = FakeRunner(fail={"BOOM": RuntimeError("x")})
    execute_plan(runner, steps, results)
    assert [(r.name, r.status) for r in results] == [
        ("account", "ok"),
        ("database", "error"),
        ("later", "skipped"),
        ("retry", "skipped"),
    ]
    assert not any("LATER" in s or "WAIT" in s or "RETRY" in s for s in runner.log)


def test_read_usage_hand_derived() -> None:
    results = [
        StepResult("a", "R", "ok", elapsed_seconds=100.0),
        StepResult("b", "R", "ok", elapsed_seconds=50.0),
    ]
    out = read_usage(FakeRunner(), NAMES, results, NO_SCRUB)
    assert out["run_seconds"] == 150.0
    assert out["estimated_credits"] == 0.0417
    note = str(out["estimate_note"])
    assert "Serverless task credits" in note
    assert "outside the monitor and outside this estimate" in note
    assert "not an upper bound" in note
    assert "each time the warehouse starts" in note
    short = read_usage(
        FakeRunner(),
        NAMES,
        [StepResult("a", "R", "ok", elapsed_seconds=10.0)],
        NO_SCRUB,
    )
    assert short["estimated_credits"] == 0.0167
    assert read_usage(FakeRunner(), NAMES, [], NO_SCRUB)["estimated_credits"] == 0.0


def test_read_usage_is_an_estimate_below_two_starts() -> None:
    results = [
        StepResult("a", "R", "ok", elapsed_seconds=10.0),
        StepResult("b", "R", "ok", elapsed_seconds=10.0),
    ]
    out = read_usage(FakeRunner(), NAMES, results, NO_SCRUB)
    assert "upper_bound_credits" not in out
    two_starts = 2 * round(60 / 3600, 4)
    assert out["estimated_credits"] == 0.0167
    assert out["estimated_credits"] < two_starts


def test_read_usage_with_rows_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class Rows(FakeRunner):
        def run(self, sql: str) -> list[tuple[object, ...]]:
            if "ACCOUNT_USAGE" in sql:
                return [(0.25, 3)]
            return super().run(sql)

    got = read_usage(Rows(), NAMES, [], NO_SCRUB)
    assert got["account_usage_credits"] == "0.25"
    assert got["account_usage_rows"] == 3
    denied = read_usage(
        FakeRunner(fail={"ACCOUNT_USAGE": RuntimeError("denied")}),
        NAMES,
        [],
        NO_SCRUB,
    )
    assert denied["account_usage_credits"] is None
    assert denied["account_usage_note"] == "not readable: denied"

    def broken() -> None:
        raise CreditsError("no rates")

    monkeypatch.setattr(run, "load_rates", broken)
    missing = read_usage(FakeRunner(), NAMES, [], NO_SCRUB)
    assert missing["estimated_credits"] is None
    assert missing["estimate_note"] == "not computed: no rates"


class FakeCursor:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.closed = False
        self.sql = ""

    def execute(self, sql: str) -> None:
        self.sql = sql
        if self.fail:
            raise RuntimeError("bad sql")

    def fetchall(self) -> list[list[object]]:
        return [[1, "a"], [2, "b"]]

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(self) -> None:
        self.cursors: list[FakeCursor] = []
        self.closed = False
        self.fail = False

    def cursor(self) -> FakeCursor:
        cursor = FakeCursor(self.fail)
        self.cursors.append(cursor)
        return cursor

    def close(self) -> None:
        self.closed = True


def test_snow_runner_rows_and_cleanup() -> None:
    connection = FakeConnection()
    runner = SnowRunner(connection)
    assert runner.run("SELECT 1") == [(1, "a"), (2, "b")]
    connection.fail = True
    with pytest.raises(RuntimeError, match="bad sql"):
        runner.run("SELECT 2")
    assert [c.closed for c in connection.cursors] == [True, True]
    runner.close()
    assert connection.closed


def fake_connector(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    module = types.ModuleType("snowflake.connector")

    def connect(**settings: Any) -> FakeConnection:
        calls.append(settings)
        return FakeConnection()

    module.__dict__["connect"] = connect
    monkeypatch.setitem(sys.modules, "snowflake.connector", module)
    return calls


def test_connect_real_with_a_password(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_connector(monkeypatch)
    runner = connect_real(read_config(ENV))
    assert isinstance(runner, SnowRunner)
    (settings,) = calls
    assert settings["account"] == "xy12345.eu-west-9"
    assert settings["user"] == "bob_the_tester"
    assert settings["role"] == "ACCOUNTADMIN"
    assert settings["password"] == "s3cret-pass-word"
    assert "authenticator" not in settings and "private_key_file" not in settings
    assert settings["session_parameters"]["QUERY_TAG"] == "ledgersnow-proof"
    assert settings["session_parameters"]["STATEMENT_TIMEOUT_IN_SECONDS"] == 900
    assert settings["login_timeout"] == 60


def test_connect_real_with_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_connector(monkeypatch)
    env = {k: v for k, v in ENV.items() if k != "LEDGERSNOW_PASSWORD"}
    env["LEDGERSNOW_PRIVATE_KEY_PATH"] = "/keys/a.p8"
    connect_real(read_config(env))
    env["LEDGERSNOW_PRIVATE_KEY_PASSPHRASE"] = "pp"
    connect_real(read_config(env))
    first, second = calls
    assert first["authenticator"] == "SNOWFLAKE_JWT"
    assert first["private_key_file"] == "/keys/a.p8"
    assert "password" not in first and "private_key_file_pwd" not in first
    assert second["private_key_file_pwd"] == "pp"


def test_package_folder_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snow_package, "__file__", None)
    with pytest.raises(ProofError, match="cannot find the ledgersnow.snow folder"):
        run.package_folder()


def test_package_folder_holds_the_handler_files() -> None:
    folder = Path(run.package_folder())
    assert (folder / "sp_reconcile.py").is_file()
    assert (folder / "udf_aging.py").is_file()


def test_the_proof_package_imports_the_connector_only_inside_a_function() -> None:
    files = sorted(PROOF_DIR.glob("*.py"))
    assert len(files) == 5
    for path in files:
        tree = ast.parse(path.read_text("utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("snowflake") for a in node.names)
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("snowflake")
    text = (PROOF_DIR / "run.py").read_text("utf-8")
    assert text.count('import_module("snowflake.connector")') == 1
    assert "import snowflake" not in text


def test_importing_the_proof_runner_does_not_load_the_connector() -> None:
    code = (
        "import sys, ledgersnow.proof.run; "
        "assert not [m for m in sys.modules if m.startswith('snowflake.')], 'loaded'"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_proof_tests_do_not_import_the_connector() -> None:
    for path in sorted((ROOT / "tests").glob("test_proof_*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("snowflake") for a in node.names)
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("snowflake")


def test_command_line_dry_run_in_a_clean_process() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "ledgersnow.proof.run", "--dry-run", "--token", TOKEN],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin"},
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[1] == "-- token 0A1B2C3D"
    assert lines[-1] == f"{exists_statements(NAMES)[-1]};"
    assert result.stderr == ""


ADMIN_PAIR = ["USE ROLE ACCOUNTADMIN", "USE SECONDARY ROLES NONE"]


def test_teardown_sends_no_secondary_roles_right_after_the_role() -> None:
    runner = FakeRunner()
    result, _ = teardown(runner, NAMES, NO_SCRUB)
    assert runner.log[:2] == ADMIN_PAIR
    assert runner.log[2] == teardown_statements(NAMES)[0][1]
    assert [s.sql for s in result.statements[:2]] == ADMIN_PAIR


def test_teardown_retry_after_reconnect_sends_the_pair_first(
    tmp_path: Path,
) -> None:
    first, second = Dying(), FakeRunner()
    runners = [first, second]
    assert go_with(lambda c: runners.pop(0), tmp_path, ["--yes", "--no-parquet"]) == 0
    assert second.log[:2] == ADMIN_PAIR
    assert second.log[2].startswith("DROP ")


def test_teardown_still_drops_when_the_role_switch_fails() -> None:
    runner = FakeRunner(fail={"USE ROLE": RuntimeError("no role")})
    result, _ = teardown(runner, NAMES, NO_SCRUB)
    assert result.status == "error"
    assert runner.log[0] == "USE ROLE ACCOUNTADMIN"
    assert "USE SECONDARY ROLES NONE" not in runner.log
    assert any(s.startswith("DROP ") for s in runner.log)


def test_teardown_still_drops_when_the_reset_fails() -> None:
    runner = FakeRunner(fail={"SECONDARY": RuntimeError("no reset")})
    result, _ = teardown(runner, NAMES, NO_SCRUB)
    assert result.status == "error"
    assert runner.log[:2] == ADMIN_PAIR
    drops = [t for _, t in teardown_statements(NAMES)]
    assert runner.log[2 : 2 + len(drops)] == drops


@pytest.mark.parametrize("needle", ["USE ROLE", "SECONDARY"])
def test_read_usage_skips_the_query_when_the_role_pair_fails(needle: str) -> None:
    runner = FakeRunner(fail={needle: RuntimeError("denied")})
    out = read_usage(runner, NAMES, [], NO_SCRUB)
    assert usage_statement(NAMES) not in runner.log
    assert str(out["account_usage_note"]).startswith("not readable")
    assert out["account_usage_credits"] is None


def test_read_usage_sends_the_pair_before_the_usage_query() -> None:
    runner = FakeRunner()
    read_usage(runner, NAMES, [], NO_SCRUB)
    assert runner.log == [*ADMIN_PAIR, usage_statement(NAMES)]


def role_lines(paths: Sequence[Path]) -> list[tuple[str, int, str]]:
    found = []
    for path in paths:
        text = path.read_text("utf-8")
        lines = text.splitlines()
        for match in re.finditer(r"use\s+role", text, re.IGNORECASE):
            number = text.count("\n", 0, match.start()) + 1
            found.append((path.name, number, lines[number - 1].strip()))
    return found


def test_no_bare_use_role_outside_the_helper() -> None:
    root = Path(run.__file__).parent
    sql_root = root.parents[2] / "sql"
    assert sql_root.is_dir()
    sql_files = sorted(p for p in sql_root.rglob("*") if p.is_file())
    assert len(sql_files) >= 22
    assert {p.name for p in root.glob("*.py")} >= {"plan.py", "run.py"}
    found = role_lines([*sorted(root.glob("*.py")), *sql_files])
    assert found == [
        ("plan.py", found[0][1], 'return [f"USE ROLE {role}", NO_SECONDARY]')
    ]


def test_the_use_role_scan_reads_any_file_name_and_split_lines(
    tmp_path: Path,
) -> None:
    (tmp_path / "notes.txt").write_text("SELECT 1;\nuse\n  Role X;\n", "utf-8")
    (tmp_path / "plain").write_text("USE ROLE Y; USE\tROLE Z;\n", "utf-8")
    (tmp_path / "clean.sql").write_text("USE SECONDARY ROLES NONE;\n", "utf-8")
    paths = sorted(p for p in tmp_path.rglob("*") if p.is_file())
    assert role_lines(paths) == [
        ("notes.txt", 2, "use"),
        ("plain", 1, "USE ROLE Y; USE\tROLE Z;"),
        ("plain", 1, "USE ROLE Y; USE\tROLE Z;"),
    ]


def test_an_interrupt_with_a_failed_save_returns_130(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run, "save", full_disk)
    runner = FakeRunner(fail={"EXECUTE TASK CORE": KeyboardInterrupt()})
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 130
    out = capsys.readouterr().out
    assert "evidence not written: OSError" in out and "teardown: ok" in out


ROLE_PAIR = ["USE ROLE ACCOUNTADMIN", "USE SECONDARY ROLES NONE"]
DROPS = [t for _, t in teardown_statements(NAMES)]
USAGE_MARK = "WAREHOUSE_METERING_HISTORY"


class FailsLate(FakeRunner):
    def __init__(self, what: str, after: str) -> None:
        super().__init__()
        self.what = what
        self.after = after
        self.fired = False

    def run(self, sql: str) -> list[tuple[object, ...]]:
        late = any(self.after in s for s in self.log)
        if sql == self.what and late and not self.fired:
            self.fired = True
            self.log.append(sql)
            raise RuntimeError("pair refused")
        return super().run(sql)


def drops_sent(runner: FakeRunner) -> list[str]:
    return [s for s in runner.log if s.startswith("DROP ") and "TABLE" not in s]


@pytest.mark.parametrize("what", ROLE_PAIR)
def test_a_failed_role_pair_in_the_teardown_gets_a_clean_retry(
    what: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = FailsLate(what, USAGE_MARK), FakeRunner()
    runners = [first, second]
    code = go_with(lambda c: runners.pop(0), tmp_path, ["--yes", "--no-parquet"])
    assert code == 0
    assert first.fired and runners == []
    assert drops_sent(first) == DROPS
    assert second.log[:2] == ROLE_PAIR
    assert drops_sent(second) == DROPS
    out = capsys.readouterr().out
    assert "teardown: ok" in out
    assert "left behind" not in out and "drop by hand" not in out
    steps = evidence_of(tmp_path)["steps"]
    assert [(s["name"], s["status"], s["error"]) for s in steps[-2:]] == [
        ("teardown", "error", "RuntimeError: pair refused"),
        ("teardown_retry", "ok", None),
    ]


@pytest.mark.parametrize("what", ROLE_PAIR)
def test_a_failed_role_pair_in_both_teardowns_exits_two(
    what: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = FailsLate(what, USAGE_MARK)
    second = FakeRunner(fail={what: RuntimeError("still refused")})
    runners = [first, second]
    code = go_with(lambda c: runners.pop(0), tmp_path, ["--yes", "--no-parquet"])
    assert code == 2
    assert first.fired and runners == []
    assert drops_sent(first) == DROPS
    assert drops_sent(second) == DROPS
    lines = capsys.readouterr().out.splitlines()
    assert not any(x.startswith("left behind") for x in lines)
    start = lines.index("drop by hand as ACCOUNTADMIN, in this order:")
    assert lines[start + 1 : start + 1 + len(DROPS)] == [f"  {t};" for t in DROPS]
    assert lines[-1] == "teardown: error"
    data = evidence_of(tmp_path)
    assert data["left_behind"] == [] and data["interrupted"] is False
    assert [(s["name"], s["status"], s["error"]) for s in data["steps"][-2:]] == [
        ("teardown", "error", "RuntimeError: pair refused"),
        ("teardown_retry", "error", "RuntimeError: still refused"),
    ]


@pytest.mark.parametrize("what", ROLE_PAIR)
def test_a_failed_role_pair_in_the_usage_read_does_not_stop_the_run(
    what: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FailsLate(what, "UNDROP TABLE")
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 0
    assert runner.fired
    assert usage_statement(NAMES) not in runner.log
    assert drops_sent(runner) == DROPS
    assert "teardown: ok" in capsys.readouterr().out
    steps = evidence_of(tmp_path)["steps"]
    assert steps[-1]["name"] == "teardown" and steps[-1]["status"] == "ok"
    assert all(s["status"] == "ok" for s in steps if s["name"] != "dynamic_table_auto")
    folder = tmp_path / "evidence" / "20261125T101530Z"
    usage = json.loads((folder / "warehouse_usage.json").read_text("utf-8"))
    assert usage["account_usage_note"] == "not readable: pair refused"
    assert usage["account_usage_credits"] is None


def test_an_object_left_by_the_first_teardown_gets_a_retry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Sticky(FakeRunner):
        def run(self, sql: str) -> list[tuple[object, ...]]:
            if sql.startswith("SHOW ROLES") and drops_sent(self):
                self.log.append(sql)
                return [("2026-01-01", NAMES.run_role)]
            return super().run(sql)

    first, second = Sticky(), FakeRunner()
    runners = [first, second]
    code = go_with(lambda c: runners.pop(0), tmp_path, ["--yes", "--no-parquet"])
    assert code == 0
    out = capsys.readouterr().out
    assert "teardown: ok" in out and "left behind" not in out
    data = evidence_of(tmp_path)
    assert data["left_behind"] == []
    assert [(s["name"], s["status"], s["error"]) for s in data["steps"][-2:]] == [
        ("teardown", "error", None),
        ("teardown_retry", "ok", None),
    ]


def test_a_preflight_query_that_fails_stops_before_anything_exists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = FakeRunner(fail={"SHOW WAREHOUSES": RuntimeError("down")})
    assert go(["--yes", "--no-parquet"], runner, tmp_path) == 1
    assert capsys.readouterr().err == "error: RuntimeError: down\n"
    assert runner.closed
    assert runner.log[-1].startswith("SHOW WAREHOUSES")
    assert len(runner.log) == 3
    assert not (tmp_path / "evidence").exists()


def test_the_dry_run_prints_the_counted_and_the_uncounted_statements(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--dry-run", "--token", TOKEN], env={}) == 0
    lines = capsys.readouterr().out.splitlines()
    heads = ("-- preflight (", "-- step ", "-- usage (", "-- teardown (")
    marks = [i for i, x in enumerate(lines) if x.startswith(heads)]
    sizes = {}
    for at, end in zip(marks, [*marks[1:], len(lines)], strict=True):
        body = "\n".join(lines[at + 1 : end])
        sizes[lines[at].split(" (")[0]] = len(code_only(body))
    steps = {k: v for k, v in sizes.items() if k.startswith("-- step ")}
    assert len(steps) == 17
    assert sum(steps.values()) - 2 * 17 == 190
    assert sizes["-- preflight"] == 5
    assert sizes["-- usage"] == 3
    assert len(DROPS) == 3 + 1 + 1 + 9
    assert sizes["-- teardown"] == 2 + 14 + 4
    assert len(sizes) == 17 + 3
    assert marks[0] == 2
