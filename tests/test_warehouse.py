import csv
import errno
import os
import re
from datetime import timedelta
from pathlib import Path

import duckdb
import pytest
from synthbiz.generate import Dataset

from ledgers import T0, Ledger, Line, lines_csv
from ledgersnow import warehouse
from ledgersnow.fake_stream import FakeStream
from ledgersnow.warehouse import (
    Batch,
    WarehouseError,
    build_mart,
    load_batch,
    merge_accounts,
    merge_core,
    split_journal_lines,
)

COLUMNS = (
    "line_id, je_id, line_no, posting_date, period, account_id, debit_cents, "
    "credit_cents, _batch_id, _file_name, _file_row_number, _loaded_at"
)


@pytest.fixture()
def env(tmp_path: Path) -> Ledger:
    return Ledger(tmp_path)


def raw_insert(
    conn: duckdb.DuckDBPyConnection,
    debit: int,
    loaded_at: str,
    file_name: str,
    row_number: int,
) -> None:
    conn.execute(
        f"INSERT INTO RAW.journal_lines ({COLUMNS}) VALUES "
        "('L1', 'JE1', 1, '2025-01-01', '2025-01', '1000', ?, 0, 'b', ?, ?, ?)",
        [debit, file_name, row_number, loaded_at],
    )


def core_debit(env: Ledger) -> list[int]:
    rows = env.conn.execute("SELECT debit_cents FROM CORE.journal_lines").fetchall()
    return [int(r[0]) for r in rows]


TIE_BREAKS = {
    "newest_loaded_at": [
        (100, "2025-01-02 10:00:00", "z.csv", 9),
        (200, "2025-01-02 11:00:00", "a.csv", 1),
    ],
    "largest_file_name": [
        (100, "2025-01-02 10:00:00", "a.csv", 9),
        (200, "2025-01-02 10:00:00", "b.csv", 1),
    ],
    "largest_row_number": [
        (100, "2025-01-02 10:00:00", "a.csv", 1),
        (200, "2025-01-02 10:00:00", "a.csv", 2),
    ],
}


@pytest.mark.parametrize("name", sorted(TIE_BREAKS))
@pytest.mark.parametrize("reverse", [False, True])
def test_dedup_picks_the_winner_at_each_tie_break(
    env: Ledger, name: str, reverse: bool
) -> None:
    rows = TIE_BREAKS[name]
    for row in reversed(rows) if reverse else rows:
        raw_insert(env.conn, *row)
    assert merge_core(env.conn, env.stream) == 1
    assert core_debit(env) == [200]


def test_two_rows_with_one_line_id_in_one_batch_leave_one_row(env: Ledger) -> None:
    lines: list[Line] = [
        ("L1", "2025-01", "1000", 100, 0),
        ("L2", "2025-01", "2000", 0, 100),
        ("L1", "2025-01", "1000", 300, 0),
    ]
    merged = env.load("journal_lines_2025-01.csv", lines)
    assert merged == 2
    count = env.conn.execute("SELECT count(*) FROM RAW.journal_lines").fetchone()
    assert count == (3,)
    assert env.core() == [
        ("L1", "2025-01", "1000", 300, 0),
        ("L2", "2025-01", "2000", 0, 100),
    ]


def test_batch_then_batch_with_a_correction_gives_the_hand_derived_state(
    env: Ledger,
) -> None:
    first: list[Line] = [
        ("L1", "2025-01", "1000", 100, 0),
        ("L2", "2025-01", "4000", 0, 100),
    ]
    assert env.load("journal_lines_2025-01.csv", first) == 2
    assert env.core() == [
        ("L1", "2025-01", "1000", 100, 0),
        ("L2", "2025-01", "4000", 0, 100),
    ]
    second: list[Line] = [
        ("L1", "2025-01", "1000", 150, 0),
        ("L3", "2025-02", "1000", 70, 0),
    ]
    assert env.load("journal_lines_2025-02.csv", second) == 2
    assert env.core() == [
        ("L1", "2025-01", "1000", 150, 0),
        ("L2", "2025-01", "4000", 0, 100),
        ("L3", "2025-02", "1000", 70, 0),
    ]
    assert env.trial_balance() == [
        ("2025-01", "1000", 150, 0, 1),
        ("2025-01", "4000", 0, 100, 1),
        ("2025-02", "1000", 70, 0, 1),
    ]


def test_a_correction_that_moves_a_line_to_another_period_updates_both(
    env: Ledger,
) -> None:
    env.load(
        "a.csv", [("L1", "2025-01", "1000", 100, 0), ("L2", "2025-01", "1000", 5, 0)]
    )
    env.load("b.csv", [("L1", "2025-02", "1000", 100, 0)])
    assert env.trial_balance() == [
        ("2025-01", "1000", 5, 0, 1),
        ("2025-02", "1000", 100, 0, 1),
    ]
    assert env.trial_balance() == env.view_trial_balance()


def test_forced_reload_doubles_raw_and_leaves_core_unchanged(env: Ledger) -> None:
    lines: list[Line] = [
        ("L1", "2025-01", "1000", 100, 0),
        ("L2", "2025-01", "4000", 0, 100),
    ]
    env.load("journal_lines_2025-01.csv", lines)
    before = (env.core(), env.trial_balance(), env.fact())
    merged = env.load("journal_lines_2025-01.csv", lines, force=True)
    count = env.conn.execute("SELECT count(*) FROM RAW.journal_lines").fetchone()
    assert count == (4,)
    assert merged == 2
    assert (env.core(), env.trial_balance(), env.fact()) == before
    assert len(before[0]) == 2


def test_second_load_of_the_same_file_gives_an_empty_stream(env: Ledger) -> None:
    lines: list[Line] = [("L1", "2025-01", "1000", 100, 0)]
    env.load("journal_lines_2025-01.csv", lines)
    assert env.load("journal_lines_2025-01.csv", lines) == 0
    assert env.core() == [("L1", "2025-01", "1000", 100, 0)]


def test_merge_with_an_empty_stream_changes_nothing(env: Ledger) -> None:
    assert merge_core(env.conn, env.stream) == 0
    assert env.core() == []


def test_failed_merge_rolls_back_and_keeps_the_stream_offset(env: Ledger) -> None:
    env.load("pre.csv", [("L0", "2025-01", "1000", 1, 0)])
    env.load("a.csv", [("L1", "2025-01", "1000", 100, 0)], merge=False)
    env.conn.execute("ALTER TABLE CORE.journal_lines DROP COLUMN memo")
    with pytest.raises(duckdb.Error):
        merge_core(env.conn, env.stream)
    assert len(env.stream.read(env.conn)) == 1
    dirty = env.conn.execute("SELECT count(*) FROM META.dirty_periods").fetchone()
    assert dirty == (0,)
    env.conn.execute("ALTER TABLE CORE.journal_lines ADD COLUMN memo VARCHAR")
    assert merge_core(env.conn, env.stream) == 1


def test_merge_inside_an_open_transaction_is_a_clean_error(env: Ledger) -> None:
    env.conn.execute("BEGIN")
    with pytest.raises(WarehouseError, match="merge into CORE needs its own"):
        merge_core(env.conn, env.stream)
    env.conn.execute("ROLLBACK")


def test_build_mart_inside_an_open_transaction_is_a_clean_error(env: Ledger) -> None:
    env.conn.execute("BEGIN")
    with pytest.raises(WarehouseError, match="build_mart needs its own"):
        build_mart(env.conn)
    env.conn.execute("ROLLBACK")


def test_merge_core_refuses_other_streams(env: Ledger) -> None:
    with pytest.raises(WarehouseError, match="append-only stream on RAW.journal_lines"):
        merge_core(env.conn, FakeStream("RAW.vendors", True))
    with pytest.raises(WarehouseError, match="append-only stream on RAW.journal_lines"):
        merge_core(env.conn, FakeStream("RAW.journal_lines", False, key=["line_id"]))


FIVE: list[Line] = [
    ("L1", "2025-01", "1000", 500, 0),
    ("L2", "2025-01", "4000", 0, 500),
    ("L3", "2025-01", "1000", 300, 0),
    ("L4", "2025-01", "2000", 0, 300),
    ("L5", "2025-02", "1000", 0, 200),
]


def test_five_entry_fixture_star_schema_and_trial_balance(env: Ledger) -> None:
    env.load("a.csv", FIVE)
    assert env.trial_balance() == [
        ("2025-01", "1000", 800, 0, 2),
        ("2025-01", "2000", 0, 300, 1),
        ("2025-01", "4000", 0, 500, 1),
        ("2025-02", "1000", 0, 200, 1),
    ]
    assert env.view_trial_balance() == env.trial_balance()
    assert env.fact() == [
        ("L1", 500),
        ("L2", -500),
        ("L3", 300),
        ("L4", -300),
        ("L5", -200),
    ]
    diffs = env.conn.execute(
        "SELECT period, sum(debit_cents) - sum(credit_cents) "
        "FROM MART.dt_trial_balance_monthly GROUP BY period ORDER BY 1"
    ).fetchall()
    assert diffs == [("2025-01", 0), ("2025-02", -200)]
    periods = env.conn.execute(
        "SELECT period, year, month, first_posting_date, last_posting_date "
        "FROM MART.dim_period ORDER BY 1"
    ).fetchall()
    assert [(p, y, m) for p, y, m, _, _ in periods] == [
        ("2025-01", 2025, 1),
        ("2025-02", 2025, 2),
    ]
    assert str(periods[0][3]) == "2025-01-01"
    assert str(periods[0][4]) == "2025-01-01"


def test_build_mart_full_matches_the_incremental_table(env: Ledger) -> None:
    env.load("a.csv", FIVE[:3])
    env.load("b.csv", FIVE[3:])
    incremental = env.trial_balance()
    build_mart(env.conn, full=True)
    assert env.trial_balance() == incremental
    assert len(incremental) == 4


def test_build_mart_with_nothing_dirty_keeps_the_table(env: Ledger) -> None:
    env.load("a.csv", FIVE)
    build_mart(env.conn)
    assert len(env.trial_balance()) == 4


def test_load_batch_result_and_skip_on_second_call(env: Ledger, tmp_path: Path) -> None:
    source = tmp_path / "x.csv"
    source.write_text(lines_csv(FIVE[:2]), encoding="utf-8")
    batch = Batch("journal_lines", source, "x.csv", "B1", env.stage, T0)
    first = load_batch(env.conn, batch)
    second = load_batch(env.conn, batch)
    assert (first.batch_id, first.files_loaded, first.rows_loaded) == ("B1", 1, 2)
    assert (second.files_loaded, second.files_skipped, second.rows_loaded) == (0, 1, 0)
    later = Batch(
        "journal_lines", source, "x.csv", "B1", env.stage, T0 + timedelta(days=1)
    )
    assert load_batch(env.conn, later).files_skipped == 1


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_split_journal_lines_by_period(
    tmp_path: Path, source_dir: Path, dataset: Dataset
) -> None:
    files = split_journal_lines(source_dir / "journal_lines.csv", tmp_path / "parts")
    assert [f.name for f in files] == [
        "journal_lines_2025-01.csv",
        "journal_lines_2025-02.csv",
        "journal_lines_2025-03.csv",
    ]
    parts = [read_rows(f) for f in files]
    assert [len(p) for p in parts] == [78, 96, 130]
    for rows, name in zip(parts, ["2025-01", "2025-02", "2025-03"], strict=True):
        assert {r["period"] for r in rows} == {name}
    joined = [r["line_id"] for rows in parts for r in rows]
    expected = [r["line_id"] for r in dataset.tables["journal_lines"]]
    assert sorted(joined) == sorted(expected)


def test_split_keeps_quotes_commas_and_empty_fields(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_text(
        "line_id,period,memo,approved_by\n"
        'L1,2025-01,"say ""hi"", ok",\n'
        "L2,2025-02,plain,AB\n",
        encoding="utf-8",
    )
    files = split_journal_lines(source, tmp_path / "out")
    assert read_rows(files[0]) == [
        {
            "line_id": "L1",
            "period": "2025-01",
            "memo": 'say "hi", ok',
            "approved_by": "",
        }
    ]
    assert read_rows(files[1])[0]["approved_by"] == "AB"


def test_split_refuses_a_bad_period(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_text("line_id,period\nL1,'; DROP\n", encoding="utf-8")
    with pytest.raises(WarehouseError, match="bad period value"):
        split_journal_lines(source, tmp_path / "out")


def test_split_replaces_links_at_a_target_name(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_text("line_id,period\nL1,2025-01\nL2,2025-02\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    (out / "journal_lines_2025-01.csv").symlink_to(victim)
    os.link(victim, out / "journal_lines_2025-02.csv")
    files = split_journal_lines(source, out)
    assert victim.read_text(encoding="utf-8") == "keep"
    assert [read_rows(f)[0]["line_id"] for f in files] == ["L1", "L2"]
    assert not files[0].is_symlink()
    assert sorted(p.name for p in out.iterdir()) == [
        "journal_lines_2025-01.csv",
        "journal_lines_2025-02.csv",
    ]


def test_split_refuses_a_folder_at_a_target_name(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_text("line_id,period\nL1,2025-01\n", encoding="utf-8")
    out = tmp_path / "out"
    (out / "journal_lines_2025-01.csv").mkdir(parents=True)
    with pytest.raises(
        WarehouseError,
        match=re.escape(
            f"cannot write journal_lines_2025-01.csv: {os.strerror(errno.EISDIR)}"
        ),
    ):
        split_journal_lines(source, out)
    assert [p.name for p in out.iterdir()] == ["journal_lines_2025-01.csv"]


def test_accounts_merge_and_dim_account(
    env: Ledger, source_dir: Path, dataset: Dataset
) -> None:
    batch = Batch(
        "chart_of_accounts",
        source_dir / "chart_of_accounts.csv",
        "chart_of_accounts.csv",
        "COA1",
        env.stage,
        T0,
    )
    load_batch(env.conn, batch)
    expected = dataset.tables["chart_of_accounts"]
    assert merge_accounts(env.conn) == len(expected) > 0
    rows = env.conn.execute(
        "SELECT account_id, account_name, account_type, normal_balance, role "
        "FROM MART.dim_account ORDER BY 1"
    ).fetchall()
    want = sorted(
        (
            r["account_id"],
            r["account_name"],
            r["account_type"],
            r["normal_balance"],
            r["role"] or None,
        )
        for r in expected
    )
    assert [tuple(r) for r in rows] == want


def test_a_renamed_account_file_updates_the_row(env: Ledger, tmp_path: Path) -> None:
    head = "account_id,account_name,account_type,normal_balance,role\n"
    for name, title in [("coa_a.csv", "Cash"), ("coa_b.csv", "Cash at bank")]:
        path = tmp_path / name
        path.write_text(head + f"1000,{title},asset,debit,\n", encoding="utf-8")
        load_batch(
            env.conn,
            Batch(
                "chart_of_accounts",
                path,
                name,
                name,
                env.stage,
                T0 + timedelta(minutes=len(title)),
            ),
        )
        merge_accounts(env.conn)
    rows = env.conn.execute(
        "SELECT account_id, account_name FROM CORE.chart_of_accounts"
    ).fetchall()
    assert rows == [("1000", "Cash at bank")]


def test_reverting_a_file_to_older_content_is_skipped_by_the_model(
    env: Ledger,
) -> None:
    old: list[Line] = [("L1", "2025-01", "1000", 100, 0)]
    new: list[Line] = [("L1", "2025-01", "1000", 200, 0)]
    env.load("f.csv", old)
    env.load("f.csv", new)
    assert env.load("f.csv", old) == 0
    assert env.core() == [("L1", "2025-01", "1000", 200, 0)]


@pytest.mark.parametrize(
    "name", ["CORE.nope", "CORE.task_merge", "task_merge_journal_lines", "CORE.task_"]
)
def test_unknown_or_partial_task_name_is_a_clean_error(name: str) -> None:
    with pytest.raises(WarehouseError, match="task not found"):
        warehouse._task_sql(name)


def test_task_name_match_is_exact_and_ignores_case() -> None:
    body = warehouse._task_sql("core.TASK_MERGE_JOURNAL_LINES")
    assert body.startswith("MERGE INTO CORE.journal_lines")


def test_split_refuses_a_quote_in_the_output_folder(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_text("line_id,period\nL1,2025-01\n", encoding="utf-8")
    with pytest.raises(WarehouseError, match="must not contain a quote"):
        split_journal_lines(source, tmp_path / "it's")


def test_an_older_load_does_not_overwrite_a_newer_core_row(env: Ledger) -> None:
    env.load("new.csv", [("L1", "2025-01", "1000", 200, 0)], at=60)
    env.load("old.csv", [("L1", "2025-01", "1000", 100, 0)], at=10)
    assert env.core() == [("L1", "2025-01", "1000", 200, 0)]
    assert env.trial_balance() == [("2025-01", "1000", 200, 0, 1)]


def test_a_load_with_the_same_time_still_updates(env: Ledger) -> None:
    env.load("a.csv", [("L1", "2025-01", "1000", 100, 0)], at=5)
    env.load("b.csv", [("L1", "2025-01", "1000", 150, 0)], at=5)
    assert env.core() == [("L1", "2025-01", "1000", 150, 0)]


def test_failed_mart_refresh_keeps_the_changed_periods(env: Ledger) -> None:
    env.load("a.csv", FIVE[:3])
    env.conn.execute("DROP TABLE MART.trial_balance_snapshot")
    env.conn.execute("CREATE TABLE MART.trial_balance_snapshot (x INTEGER)")
    env.load("b.csv", FIVE[3:], merge=False)
    env.conn.execute("CREATE TABLE IF NOT EXISTS META.dirty_periods (period VARCHAR)")
    env.conn.execute("INSERT INTO META.dirty_periods VALUES ('2025-02')")
    with pytest.raises(duckdb.Error):
        build_mart(env.conn)
    rows = env.conn.execute("SELECT period FROM META.dirty_periods").fetchall()
    assert rows == [("2025-02",)]
