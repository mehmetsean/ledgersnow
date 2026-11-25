from pathlib import Path

import duckdb
from hypothesis import example, given, settings
from hypothesis import strategies as st
from synthbiz.generate import Dataset

from ledgers import Line, ledger, naive_trial_balance
from ledgersnow.fake_stream import FakeStream
from ledgersnow.warehouse import split_journal_lines

LIMITS = settings(max_examples=40, deadline=None)

line_strategy = st.tuples(
    st.sampled_from(["L1", "L2", "L3", "L4", "L5"]),
    st.sampled_from(["2025-01", "2025-02", "2025-03"]),
    st.sampled_from(["1000", "2000", "4000"]),
    st.integers(min_value=0, max_value=1000),
    st.integers(min_value=0, max_value=1000),
)
ledgers_strategy = st.lists(line_strategy, min_size=1, max_size=14)


def chunks(lines: list[Line], cuts: list[int]) -> list[list[Line]]:
    points = sorted({c % len(lines) for c in cuts} - {0})
    bounds = [0, *points, len(lines)]
    return [lines[a:b] for a, b in zip(bounds, bounds[1:], strict=False)]


MOVED: list[Line] = [
    ("L1", "2025-01", "1000", 5, 0),
    ("L2", "2025-01", "2000", 0, 5),
    ("L1", "2025-03", "4000", 7, 0),
]


@LIMITS
@given(lines=ledgers_strategy, cuts=st.lists(st.integers(min_value=0), max_size=4))
@example(lines=MOVED, cuts=[2])
@example(lines=MOVED, cuts=[1, 2])
def test_incremental_equals_full_and_the_naive_reference(
    lines: list[Line], cuts: list[int]
) -> None:
    with ledger() as full, ledger() as step:
        full.load("all.csv", lines)
        for number, part in enumerate(chunks(lines, cuts)):
            step.load(f"b{number}.csv", part)
        assert step.core() == full.core()
        assert step.fact() == full.fact()
        assert step.trial_balance() == full.trial_balance()
        assert step.view_trial_balance() == full.view_trial_balance()
        assert step.trial_balance() == step.view_trial_balance()
        assert full.trial_balance() == naive_trial_balance(lines)
        assert step.view_trial_balance() == naive_trial_balance(lines)


def test_two_files_with_a_moved_line_give_the_hand_derived_balance() -> None:
    first: list[Line] = MOVED[:2]
    second: list[Line] = MOVED[2:]
    expected = [
        ("2025-01", "2000", 0, 5, 1),
        ("2025-03", "4000", 7, 0, 1),
    ]
    with ledger() as env:
        env.load("a.csv", first)
        env.load("b.csv", second)
        assert env.trial_balance() == expected
        assert env.view_trial_balance() == expected
        assert naive_trial_balance(first + second) == expected


@LIMITS
@given(lines=ledgers_strategy)
def test_differential_trial_balance_against_a_naive_sum(lines: list[Line]) -> None:
    with ledger() as env:
        env.load("all.csv", lines)
        expected = naive_trial_balance(lines)
        assert env.view_trial_balance() == expected
        assert env.trial_balance() == expected
        total = sum(row[2] for row in expected)
        got = env.conn.execute("SELECT sum(debit_cents) FROM MART.fct_gl_line")
        assert got.fetchone() == (total,)


def version_lines(file_number: int, version: int) -> list[Line]:
    period = f"2025-0{file_number + 1}"
    base = 10 * (version + 1) + file_number
    return [
        (f"F{file_number}A", period, "1000", base, 0),
        (f"F{file_number}B", period, "2000", 0, base),
    ]


ops = st.tuples(st.integers(min_value=0, max_value=2), st.booleans())


@LIMITS
@given(sequence=st.lists(ops, min_size=1, max_size=10))
def test_reload_and_corrected_loads_equal_loading_the_final_files_once(
    sequence: list[tuple[int, bool]],
) -> None:
    final: dict[int, int] = {}
    with ledger() as repeated, ledger() as once:
        for file_number, correct in sequence:
            version = final.get(file_number, -1)
            if correct or version < 0:
                version += 1
            final[file_number] = version
            name = f"journal_lines_f{file_number}.csv"
            repeated.load(name, version_lines(file_number, version))
        for file_number, version in sorted(final.items()):
            name = f"journal_lines_f{file_number}.csv"
            once.load(name, version_lines(file_number, version))
        assert repeated.core() == once.core()
        assert repeated.trial_balance() == once.trial_balance()
        assert repeated.trial_balance() == repeated.view_trial_balance()


stream_ops = st.lists(
    st.one_of(st.integers(min_value=1, max_value=4), st.just(0)), max_size=12
)


@LIMITS
@given(sequence=stream_ops)
def test_append_only_stream_returns_each_insert_exactly_once(
    sequence: list[int],
) -> None:
    conn = duckdb.connect()
    conn.execute("CREATE SCHEMA RAW")
    conn.execute("CREATE TABLE RAW.t (n INTEGER)")
    stream = FakeStream("RAW.t", True)
    inserted = 0
    consumed = 0
    pending = 0
    for op in sequence:
        if op == 0:
            assert len(stream.read(conn)) == pending
            assert stream.consume(conn) == pending
            consumed += pending
            pending = 0
            assert stream.read(conn) == []
        else:
            for _ in range(op):
                conn.execute("INSERT INTO RAW.t VALUES (?)", [inserted])
                inserted += 1
                pending += 1
    consumed += stream.consume(conn)
    assert consumed == inserted


def test_incremental_equals_full_on_synthbiz_data(
    tmp_path: Path, source_dir: Path, dataset: Dataset
) -> None:
    files = split_journal_lines(source_dir / "journal_lines.csv", tmp_path / "parts")
    assert len(files) == 3
    with ledger() as step, ledger() as full:
        for file in files:
            step.load_file(file)
        full.load_file(source_dir / "journal_lines.csv")
        assert step.core() == full.core()
        assert step.trial_balance() == full.trial_balance()
        assert step.fact() == full.fact()
        assert len(step.core()) == len(dataset.tables["journal_lines"]) > 0
