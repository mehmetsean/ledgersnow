from collections import defaultdict
from pathlib import Path

import pytest
from synthbiz.generate import Dataset

from ledgers import Ledger, Line, ledger, naive_trial_balance
from ledgersnow.warehouse import split_journal_lines

GOLDEN_ROWS = {"2025-01": 78, "2025-02": 96, "2025-03": 130}
GOLDEN_TOTAL_ROWS = 304
GOLDEN_DEBIT_CENTS = 178_492_605


@pytest.fixture(scope="module")
def loaded(
    tmp_path_factory: pytest.TempPathFactory, source_dir: Path
) -> tuple[Ledger, list[Path]]:
    folder = tmp_path_factory.mktemp("loaded")
    files = split_journal_lines(source_dir / "journal_lines.csv", folder / "parts")
    env = Ledger(folder)
    for file in files:
        env.load_file(file)
    return env, files


def lines_of(dataset: Dataset) -> list[Line]:
    return [
        (
            r["line_id"],
            r["period"],
            r["account_id"],
            int(r["debit_cents"]),
            int(r["credit_cents"]),
        )
        for r in dataset.tables["journal_lines"]
    ]


def test_golden_counts_with_independent_sums(
    loaded: tuple[Ledger, list[Path]], dataset: Dataset
) -> None:
    env, _ = loaded
    per_period: dict[str, int] = defaultdict(int)
    debit = 0
    credit = 0
    for row in dataset.tables["journal_lines"]:
        per_period[row["period"]] += 1
        debit += int(row["debit_cents"])
        credit += int(row["credit_cents"])
    assert dict(per_period) == GOLDEN_ROWS
    assert sum(GOLDEN_ROWS.values()) == GOLDEN_TOTAL_ROWS
    assert debit == credit == GOLDEN_DEBIT_CENTS
    total = env.conn.execute(
        "SELECT count(*), sum(debit_cents), sum(credit_cents) FROM CORE.journal_lines"
    ).fetchone()
    assert total == (GOLDEN_TOTAL_ROWS, GOLDEN_DEBIT_CENTS, GOLDEN_DEBIT_CENTS)
    counts = env.conn.execute(
        "SELECT period, count(*) FROM CORE.journal_lines GROUP BY period ORDER BY 1"
    ).fetchall()
    assert dict(counts) == GOLDEN_ROWS


def test_trial_balance_matches_a_pure_python_sum(
    loaded: tuple[Ledger, list[Path]], dataset: Dataset
) -> None:
    env, _ = loaded
    expected = naive_trial_balance(lines_of(dataset))
    assert len(expected) > 0
    assert env.trial_balance() == expected
    assert env.view_trial_balance() == expected


def test_clean_data_balances_in_every_period(loaded: tuple[Ledger, list[Path]]) -> None:
    env, _ = loaded
    rows = env.conn.execute(
        "SELECT period, sum(debit_cents) - sum(credit_cents) "
        "FROM MART.trial_balance_snapshot GROUP BY period ORDER BY 1"
    ).fetchall()
    assert [p for p, _ in rows] == sorted(GOLDEN_ROWS)
    assert {d for _, d in rows} == {0}


def test_a_planted_unbalanced_entry_shows_a_difference(
    tmp_path: Path, source_dir: Path
) -> None:
    files = split_journal_lines(source_dir / "journal_lines.csv", tmp_path / "parts")
    with ledger() as env:
        for file in files:
            env.load_file(file)
        env.load("planted.csv", [("PLANTED-1", "2025-02", "1000", 12_345, 0)])
        rows = env.conn.execute(
            "SELECT period, sum(debit_cents) - sum(credit_cents) AS diff "
            "FROM MART.trial_balance_snapshot GROUP BY period ORDER BY 1"
        ).fetchall()
        assert rows == [("2025-01", 0), ("2025-02", 12_345), ("2025-03", 0)]
        count = env.conn.execute(
            "SELECT count(*) FROM MART.fct_gl_line WHERE line_id = 'PLANTED-1'"
        ).fetchone()
        assert count == (1,)


def test_star_schema_rows(loaded: tuple[Ledger, list[Path]], dataset: Dataset) -> None:
    env, _ = loaded
    fact = env.conn.execute("SELECT count(*) FROM MART.fct_gl_line").fetchone()
    assert fact == (GOLDEN_TOTAL_ROWS,)
    periods = env.conn.execute("SELECT period FROM MART.dim_period ORDER BY 1")
    assert [p for (p,) in periods.fetchall()] == sorted(GOLDEN_ROWS)
    net = env.conn.execute("SELECT sum(net_cents) FROM MART.fct_gl_line").fetchone()
    assert net == (0,)
