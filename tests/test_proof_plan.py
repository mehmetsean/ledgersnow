import csv
import errno
import importlib.util
import os
import re
import shutil
from pathlib import Path

import duckdb
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgersnow.proof import plan
from ledgersnow.proof.names import ALL_DEV, make_names
from ledgersnow.proof.plan import (
    DataFiles,
    PlanError,
    Step,
    build_steps,
    check_folder,
    code_only,
    prepare_data,
    put,
    sql_file,
)
from ledgersnow.schema import columns
from ledgersnow.sqlcheck import check_statement
from ledgersnow.warehouse import split_journal_lines as real

ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT / "sql"
TOKEN = "0A1B2C3D"
NAMES = make_names(TOKEN)
GENERIC = "generic command in sqlglot and no rule covers this kind"
STEP_NAMES = [
    "resource_monitor",
    "run_role",
    "warehouse",
    "database",
    "migrations",
    "dynamic_table_incremental",
    "dynamic_table_auto",
    "task_graph",
    "load_first_batch",
    "load_second_batch",
    "load_parquet_batch",
    "change_capture",
    "snowpark",
    "security",
    "time_travel",
    "clone_policies",
    "undrop",
]


@pytest.fixture(scope="module")
def data(tmp_path_factory: pytest.TempPathFactory) -> DataFiles:
    work = tmp_path_factory.mktemp("proof_data")
    return prepare_data(work, parquet=True, folder="<DATA_DIR>")


@pytest.fixture(scope="module")
def work_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    work = tmp_path_factory.mktemp("proof_real")
    prepare_data(work, parquet=True)
    return work


@pytest.fixture(scope="module")
def steps(data: DataFiles) -> list[Step]:
    return build_steps(NAMES, data, "<PACKAGE_DIR>")


def all_statements(steps: list[Step]) -> list[str]:
    return [s for step in steps for s in step.statements]


def source_counts(source_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    with (source_dir / "journal_lines.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            counts[row["period"]] = counts.get(row["period"], 0) + 1
    return counts


def test_prepare_data_files_and_counts(work_dir: Path, source_dir: Path) -> None:
    upload = work_dir / "upload"
    want = source_counts(source_dir)
    periods = sorted(want)
    assert len(periods) == 3
    names = sorted(p.name for p in upload.iterdir())
    expected = ["chart_of_accounts.csv", f"journal_lines_{periods[2]}.parquet"]
    expected += [f"journal_lines_{p}.csv" for p in periods]
    assert names == sorted(expected)
    for period in periods:
        lines = (upload / f"journal_lines_{period}.csv").read_text("utf-8")
        assert len(lines.splitlines()) - 1 == want[period] > 0


def test_prepare_data_result(work_dir: Path, source_dir: Path, tmp_path: Path) -> None:
    result = prepare_data(tmp_path, parquet=True)
    want = source_counts(source_dir)
    assert result.periods == tuple(sorted(want))
    assert dict(result.counts) == want
    assert result.folder == str(tmp_path / "upload")
    assert result.parquet is True


def test_parquet_batch_holds_only_the_last_period(
    work_dir: Path, source_dir: Path
) -> None:
    want = source_counts(source_dir)
    last = sorted(want)[-1]
    path = work_dir / "upload" / f"journal_lines_{last}.parquet"
    conn = duckdb.connect()
    rows = conn.execute(
        "SELECT period, count(*) FROM read_parquet(?) GROUP BY period", [str(path)]
    ).fetchall()
    cols = [
        r[0]
        for r in conn.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]
        ).fetchall()
    ]
    assert rows == [(last, want[last])]
    assert cols == columns("journal_lines")


def test_prepare_data_without_parquet(tmp_path: Path) -> None:
    result = prepare_data(tmp_path, parquet=False, folder="<DATA_DIR>")
    assert result.parquet is False
    assert not list((tmp_path / "upload").glob("*.parquet"))
    steps = build_steps(NAMES, result, "<PACKAGE_DIR>")
    assert [s.name for s in steps] == [
        n for n in STEP_NAMES if n != "load_parquet_batch"
    ]


def test_prepare_data_needs_pyarrow_for_parquet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda n: None if n == "pyarrow" else real(n)
    )
    with pytest.raises(
        PlanError,
        match=re.escape("pyarrow is needed for the Parquet batch, or use --no-parquet"),
    ):
        prepare_data(tmp_path, parquet=True)
    assert not (tmp_path / "source").exists()


def test_prepare_data_needs_the_expected_number_of_periods(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        plan, "split_journal_lines", lambda src, out: real(src, out)[:2]
    )
    with pytest.raises(PlanError, match="expected 3 periods, found 2"):
        prepare_data(tmp_path, parquet=False)


@pytest.mark.parametrize(
    "name", ["chart_of_accounts.csv", "journal_lines_2025-03.parquet"]
)
def test_prepare_data_replaces_a_link_at_an_upload_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")

    def planted(src: Path, out: Path) -> list[Path]:
        files = real(src, out)
        (out / name).symlink_to(victim)
        return files

    monkeypatch.setattr(plan, "split_journal_lines", planted)
    prepare_data(tmp_path / "work", parquet=True)
    assert victim.read_text(encoding="utf-8") == "keep"
    target = tmp_path / "work" / "upload" / name
    assert not target.is_symlink() and target.stat().st_size > 0


@pytest.mark.parametrize(
    "name", ["chart_of_accounts.csv", "journal_lines_2025-03.parquet"]
)
def test_prepare_data_refuses_a_folder_at_an_upload_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    def planted(src: Path, out: Path) -> list[Path]:
        files = real(src, out)
        (out / name).mkdir()
        return files

    monkeypatch.setattr(plan, "split_journal_lines", planted)
    with pytest.raises(
        PlanError,
        match=re.escape(f"cannot write {name}: {os.strerror(errno.EISDIR)}"),
    ):
        prepare_data(tmp_path / "work", parquet=True)


@pytest.mark.parametrize("bad", ["a'b", "a\\b", "a\nb", "", "a\x00b"])
def test_check_folder_refuses(bad: str) -> None:
    with pytest.raises(
        PlanError,
        match=re.escape("folder text must not hold a quote, backslash or control"),
    ):
        check_folder(bad)


def test_check_folder_accepts_spaces_and_placeholders() -> None:
    assert check_folder("/a b/c") == "/a b/c"
    assert check_folder("<DATA_DIR>") == "<DATA_DIR>"


def test_put_text() -> None:
    assert put("/x y", "a.csv") == (
        "PUT 'file:///x y/a.csv' @RAW.ledger_stage AUTO_COMPRESS = FALSE "
        "OVERWRITE = TRUE"
    )
    with pytest.raises(PlanError, match="folder text must not hold"):
        put("/x", "a'.csv")


def test_code_only_drops_comments() -> None:
    assert code_only("-- a\nSELECT 1; /* b */ SELECT 2;\n-- c") == [
        "SELECT 1",
        "SELECT 2",
    ]


def test_sql_file_renames_and_reports_a_missing_file() -> None:
    found = sql_file(SQL_DIR / "ops" / "warehouse.sql", NAMES)
    assert found[0].startswith(
        "CREATE WAREHOUSE IF NOT EXISTS LEDGERSNOW_PROOF_0A1B2C3D_WH WITH"
    )
    assert found[1] == (
        "ALTER WAREHOUSE LEDGERSNOW_PROOF_0A1B2C3D_WH SET "
        "RESOURCE_MONITOR = LEDGERSNOW_PROOF_0A1B2C3D_MON"
    )
    with pytest.raises(PlanError, match="cannot read nope.sql: No such file"):
        sql_file(SQL_DIR / "nope.sql", NAMES)


def test_step_names_and_roles(steps: list[Step]) -> None:
    assert [s.name for s in steps] == STEP_NAMES
    roles = [s.role for s in steps]
    assert roles[:3] == ["ACCOUNTADMIN"] * 3
    assert roles[3:] == [NAMES.run_role] * 14
    assert len({s.name for s in steps}) == len(steps)


def test_only_the_auto_step_waits_for_a_failure(steps: list[Step]) -> None:
    waiting = {s.name: s.when_failed for s in steps if s.when_failed}
    assert waiting == {"dynamic_table_auto": "dynamic_table_incremental"}


def test_dynamic_table_attempts_differ_only_in_the_mode(steps: list[Step]) -> None:
    by_name = {s.name: s for s in steps}
    first = by_name["dynamic_table_incremental"].statements[-1]
    second = by_name["dynamic_table_auto"].statements[-1]
    assert "REFRESH_MODE = INCREMENTAL" in first
    assert "REFRESH_MODE = AUTO" in second
    assert first.replace("INCREMENTAL", "AUTO") == second
    assert "LEDGERSNOW_PROOF_0A1B2C3D_WH" in first


def test_monitor_statement_text(steps: list[Step]) -> None:
    assert steps[0].statements == (
        "CREATE RESOURCE MONITOR LEDGERSNOW_PROOF_0A1B2C3D_MON WITH\n"
        "    CREDIT_QUOTA = 2\n"
        "    FREQUENCY = MONTHLY\n"
        "    START_TIMESTAMP = IMMEDIATELY\n"
        "    TRIGGERS\n"
        "        ON 50 PERCENT DO NOTIFY\n"
        "        ON 90 PERCENT DO SUSPEND\n"
        "        ON 100 PERCENT DO SUSPEND_IMMEDIATE",
    )


def test_run_role_step_text(steps: list[Step]) -> None:
    run = "LEDGERSNOW_PROOF_0A1B2C3D_RUN"
    assert steps[1].statements == (
        f"CREATE ROLE {run}",
        f"GRANT ROLE {run} TO ROLE SYSADMIN",
        f"GRANT CREATE DATABASE ON ACCOUNT TO ROLE {run}",
        f"GRANT CREATE ROLE ON ACCOUNT TO ROLE {run}",
        f"GRANT EXECUTE TASK ON ACCOUNT TO ROLE {run}",
        f"GRANT EXECUTE MANAGED TASK ON ACCOUNT TO ROLE {run}",
        f"GRANT APPLY MASKING POLICY ON ACCOUNT TO ROLE {run}",
        f"GRANT APPLY ROW ACCESS POLICY ON ACCOUNT TO ROLE {run}",
    )


def test_no_dev_name_and_no_account_admin_grant(steps: list[Step]) -> None:
    dev = {w.upper() for w in ALL_DEV}
    for statement in all_statements(steps):
        words = {w.upper() for w in re.findall(r"[A-Za-z0-9_$]+", statement)}
        assert not dev & words, statement
        assert "GRANT ROLE ACCOUNTADMIN" not in statement.upper()
        assert "PASSWORD" not in statement.upper()


def test_every_created_account_object_is_a_proof_name(steps: list[Step]) -> None:
    made = []
    for statement in all_statements(steps):
        found = re.match(
            r"CREATE (?:OR REPLACE )?(DATABASE|WAREHOUSE|RESOURCE MONITOR|ROLE) "
            r"(?:IF NOT EXISTS )?(\S+)",
            statement,
        )
        if found:
            made.append(found.group(2))
    assert len(made) == len(set(made))
    assert set(made) == set(NAMES.every_name())


def test_teardown_drops_every_name_in_a_safe_order() -> None:
    drops = plan.teardown_statements(NAMES)
    assert all(role == "ACCOUNTADMIN" for role, _ in drops)
    texts = [t for _, t in drops]
    assert not any("ALTER" in t or "TASK" in t for t in texts)
    dropped = [t.split()[-1] for t in texts]
    assert sorted(dropped) == sorted(NAMES.every_name())
    assert dropped[-1] == NAMES.run_role
    assert dropped[:3] == [NAMES.clone_past, NAMES.clone, NAMES.database]
    assert all(" IF EXISTS " in t for t in texts)


def test_exists_and_preflight_statements() -> None:
    like = "LIKE 'LEDGERSNOW_PROOF_0A1B2C3D%'"
    assert plan.exists_statements(NAMES) == [
        f"SHOW DATABASES {like}",
        f"SHOW WAREHOUSES {like}",
        f"SHOW RESOURCE MONITORS {like}",
        f"SHOW ROLES {like}",
    ]
    assert plan.preflight_statements(NAMES)[0] == "SELECT CURRENT_ROLE()"
    assert len(plan.preflight_statements(NAMES)) == 5


def test_usage_statement() -> None:
    assert plan.usage_statement(NAMES) == (
        "SELECT SUM(CREDITS_USED) AS credits_used, COUNT(*) AS rows_seen FROM "
        "SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY "
        "WHERE WAREHOUSE_NAME = 'LEDGERSNOW_PROOF_0A1B2C3D_WH'"
    )


def test_load_first_batch_hand_derived(steps: list[Step], data: DataFiles) -> None:
    first = data.periods[0]
    step = next(s for s in steps if s.name == "load_first_batch")
    texts = list(step.statements)
    assert texts[2:4] == [
        "PUT 'file://<DATA_DIR>/chart_of_accounts.csv' @RAW.ledger_stage "
        "AUTO_COMPRESS = FALSE OVERWRITE = TRUE",
        f"PUT 'file://<DATA_DIR>/journal_lines_{first}.csv' @RAW.ledger_stage "
        "AUTO_COMPRESS = FALSE OVERWRITE = TRUE",
    ]
    copies = [t for t in texts if t.startswith("COPY INTO RAW.journal_lines")]
    assert len(copies) == 3
    assert copies[0] == copies[1]
    assert copies[2] == f"{copies[0]}\nFORCE = TRUE"
    assert copies[0].endswith("ON_ERROR = ABORT_STATEMENT")
    assert "PATTERN = 'journal_lines.*[.]csv'" in copies[0]
    labels = []
    for text in texts:
        found = re.search(r"AS (raw_rows_\w+),", text)
        if found:
            labels.append(found.group(1))
    assert labels == [
        "raw_rows_after_first_copy",
        "raw_rows_after_second_copy",
        "raw_rows_after_force_copy",
    ]


def test_later_batches_put_one_file_each(steps: list[Step], data: DataFiles) -> None:
    second = next(s for s in steps if s.name == "load_second_batch")
    third = next(s for s in steps if s.name == "load_parquet_batch")
    puts2 = [t for t in second.statements if t.startswith("PUT")]
    puts3 = [t for t in third.statements if t.startswith("PUT")]
    assert puts2 == [put("<DATA_DIR>", f"journal_lines_{data.periods[1]}.csv")]
    assert puts3 == [put("<DATA_DIR>", f"journal_lines_{data.periods[2]}.parquet")]
    assert any("FORMAT_NAME = 'RAW.LEDGER_PARQUET'" in t for t in third.statements)


def test_change_capture_statements(steps: list[Step]) -> None:
    step = next(s for s in steps if s.name == "change_capture")
    texts = step.statements
    assert "EXECUTE TASK CORE.task_ledger_root" in texts
    assert "SELECT SYSTEM$WAIT(60)" in texts
    assert "ALTER DYNAMIC TABLE MART.dt_trial_balance_monthly REFRESH" in texts
    assert any(t.startswith("SHOW DYNAMIC TABLES LIKE") for t in texts)
    before = texts.index(
        "SELECT SYSTEM$STREAM_HAS_DATA('RAW.JOURNAL_LINES_STREAM') AS has_data_before"
    )
    run = texts.index("EXECUTE TASK CORE.task_ledger_root")
    after = texts.index(
        "SELECT SYSTEM$STREAM_HAS_DATA('RAW.JOURNAL_LINES_STREAM') AS has_data_after"
    )
    assert before < run < after


def test_task_history_read_is_limited_and_newest_first(steps: list[Step]) -> None:
    step = next(s for s in steps if s.name == "change_capture")
    (text,) = [t for t in step.statements if "TASK_HISTORY" in t]
    assert text == (
        "SELECT name, state, error_message FROM TABLE("
        "INFORMATION_SCHEMA.TASK_HISTORY(RESULT_LIMIT => 20)) "
        "ORDER BY scheduled_time DESC"
    )


def test_ownership_move_copies_the_current_grants(steps: list[Step]) -> None:
    move = next(s for s in steps[2].statements if "OWNERSHIP" in s)
    assert move == (
        f"GRANT OWNERSHIP ON WAREHOUSE {NAMES.warehouse} TO ROLE "
        f"{NAMES.run_role} COPY CURRENT GRANTS"
    )


def test_each_role_query_counts_masked_rows(steps: list[Step]) -> None:
    step = next(s for s in steps if s.name == "security")
    queries = [
        t for t in step.statements if t.startswith("SELECT COUNT(*) AS rows_seen,")
    ]
    head = (
        "SELECT COUNT(*) AS rows_seen, COUNT_IF(created_by = '***MASKED***') AS "
        "masked_rows, COUNT(DISTINCT source_type) AS source_types FROM "
    )
    db = "LEDGERSNOW_PROOF_0A1B2C3D"
    assert queries == [
        head + f"{db}.CORE.journal_lines",
        head + f"{db}.MART.FCT_GL_LINE",
        head + f"{db}.MART.FCT_GL_LINE",
    ]


def test_every_role_switch_turns_secondary_roles_off(steps: list[Step]) -> None:
    step = next(s for s in steps if s.name == "security")
    texts = step.statements
    uses = [i for i, t in enumerate(texts) if t.startswith("USE ROLE")]
    assert len(uses) == 4
    for at in uses:
        assert texts[at + 1] == "USE SECONDARY ROLES NONE"
    assert texts[-1] == "USE SECONDARY ROLES NONE"


def test_the_loader_never_reads_the_mart(steps: list[Step]) -> None:
    step = next(s for s in steps if s.name == "security")
    texts = step.statements
    at = texts.index(f"USE ROLE {NAMES.role('LEDGER_LOADER')}")
    after = texts[at + 1 : at + 3]
    assert after[0] == "USE SECONDARY ROLES NONE"
    assert "MART" not in after[1]
    assert "CORE.journal_lines" in after[1]


def test_found_rows_matches_the_prefix_not_the_underscore_pattern() -> None:
    mine = ("2026", NAMES.run_role)
    other = ("2026", "LEDGERSNOWXPROOFX0A1B2C3D_RUN")
    lower = ("2026", NAMES.warehouse.lower())
    assert plan.found_rows(NAMES, [mine, other, lower]) == [mine, lower]
    assert plan.found_rows(NAMES, [(NAMES.database,), ("x", "y", NAMES.database)]) == [
        (NAMES.database,)
    ]
    assert plan.found_rows(NAMES, []) == []


def test_snowpark_step(steps: list[Step], data: DataFiles) -> None:
    step = next(s for s in steps if s.name == "snowpark")
    texts = step.statements
    assert texts[2] == put("<PACKAGE_DIR>", "sp_reconcile.py")
    assert texts[3] == put("<PACKAGE_DIR>", "udf_aging.py")
    assert texts[4].startswith("CREATE OR REPLACE PROCEDURE META.reconcile")
    assert texts[5].startswith("CREATE OR REPLACE FUNCTION META.aging_bucket")
    assert texts[6] == f"CALL META.reconcile('{data.periods[0]}')"


def test_security_step_uses_each_functional_role_once(steps: list[Step]) -> None:
    step = next(s for s in steps if s.name == "security")
    uses = [t for t in step.statements if t.startswith("USE ROLE")]
    assert uses == [
        f"USE ROLE {NAMES.role('LEDGER_LOADER')}",
        f"USE ROLE {NAMES.role('LEDGER_ANALYST')}",
        f"USE ROLE {NAMES.role('LEDGER_VIEWER')}",
        f"USE ROLE {NAMES.run_role}",
    ]
    at = step.statements.index(uses[0])
    assert step.statements[at + 2].startswith("SELECT COUNT(*) AS rows_seen,")
    assert step.statements[-2] == uses[-1]
    attach = [t for t in step.statements if t.startswith("ALTER TABLE")]
    assert len(attach) == 2


def test_release_split_hand_derived(steps: list[Step]) -> None:
    db = "LEDGERSNOW_PROOF_0A1B2C3D"
    by = {s.name: list(s.statements) for s in steps}
    travel, clones, undrop = by["time_travel"], by["clone_policies"], by["undrop"]
    assert "release" not in by
    assert f"CREATE DATABASE {db}_PAST CLONE {db} AT (OFFSET => -10)" in travel
    assert "SELECT SYSTEM$WAIT(20)" in travel
    assert len([t for t in travel if "AT (OFFSET" in t]) == 2
    assert f"CREATE DATABASE {db}_CLONE CLONE {db}" in clones
    reads = [t for t in clones if "POLICY_REFERENCES" in t]
    assert len(reads) == 2
    assert f"'{db}_CLONE.CORE.JOURNAL_LINES'" in reads[0]
    assert f"'{db}.CORE.JOURNAL_LINES'" in reads[1]
    drop, back = f"DROP TABLE {db}.META.tt_demo", f"UNDROP TABLE {db}.META.tt_demo"
    assert undrop.index(drop) + 1 == undrop.index(back)
    assert back not in travel + clones


def test_every_release_step_sets_its_own_database(steps: list[Step]) -> None:
    for name in ("time_travel", "clone_policies", "undrop"):
        step = next(s for s in steps if s.name == name)
        assert step.statements[0] == f"USE DATABASE {NAMES.database}"


def test_every_statement_passes_the_text_rules(steps: list[Step]) -> None:
    checked = 0
    for step in steps:
        for statement in step.statements:
            for kind, message in check_statement(statement):
                account_grant = kind == "GRANT" and " ON ACCOUNT " in statement
                assert message == GENERIC or account_grant, (kind, message, statement)
            checked += 1
    assert checked > 100


def test_teardown_and_preflight_statements_pass_the_text_rules() -> None:
    texts = [t for _, t in plan.teardown_statements(NAMES)]
    texts += plan.preflight_statements(NAMES) + [plan.usage_statement(NAMES)]
    for statement in texts:
        for kind, message in check_statement(statement):
            assert message == GENERIC, (kind, message, statement)


def test_a_changed_dynamic_table_migration_is_refused(
    data: DataFiles, tmp_path: Path
) -> None:
    copy = tmp_path / "sql"
    shutil.copytree(SQL_DIR, copy)
    path = copy / "migrations" / "V007__dynamic_table.sql"
    path.write_text(path.read_text("utf-8").replace("INCREMENTAL", "FULL"), "utf-8")
    with pytest.raises(
        PlanError, match="the dynamic table migration has an unexpected shape"
    ):
        build_steps(NAMES, data, "<PACKAGE_DIR>", copy)


@settings(max_examples=15, deadline=None)
@given(st.from_regex(r"[0-9A-F]{8}", fullmatch=True))
def test_plan_for_any_token_uses_only_that_token(token: str) -> None:
    names = make_names(token)
    data = DataFiles("<DATA_DIR>", ("2025-01", "2025-02", "2025-03"), {}, True)
    built = build_steps(names, data, "<PACKAGE_DIR>")
    assert [s.name for s in built] == STEP_NAMES
    found = set()
    for statement in all_statements(built):
        found |= set(re.findall(r"LEDGERSNOW_PROOF_([0-9A-F]{8})", statement))
    assert found == {token}
