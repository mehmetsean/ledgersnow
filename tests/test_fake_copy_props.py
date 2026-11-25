import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgersnow.fake_copy import FakeStage, copy_into, load_history
from ledgersnow.migrate import apply, load_migrations

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime.fromtimestamp(1_764_000_000, tz=UTC)
DAY = timedelta(days=1)
NAMES = ["a.csv", "b.csv", "c.csv"]
LIMITS = settings(max_examples=40, deadline=None)

row_lists = st.lists(st.integers(min_value=0, max_value=999), max_size=4)


def fresh() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    apply(conn, load_migrations(ROOT / "sql" / "migrations"))
    return conn


def make_source(folder: Path, terms: list[int]) -> Path:
    path = folder / "source.csv"
    lines = ["vendor_id,vendor_name,category,terms_days"]
    for number, value in enumerate(terms):
        lines.append(f"V{number},Name {number},cat,{value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def raw_count(conn: duckdb.DuckDBPyConnection) -> int:
    row = conn.execute("SELECT count(*) FROM RAW.vendors").fetchone()
    assert row is not None
    return int(row[0])


@LIMITS
@given(files=st.dictionaries(st.sampled_from(NAMES), row_lists, min_size=1))
def test_loading_the_same_files_twice_never_duplicates(
    files: dict[str, list[int]],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        stage = FakeStage(folder / "stage")
        for name, terms in files.items():
            stage.put(make_source(folder, terms), now=T0, name=name)
        conn = fresh()
        first = copy_into(conn, "vendors", stage, ".*", now=T0)
        second = copy_into(conn, "vendors", stage, ".*", now=T0 + DAY)
        total = sum(len(v) for v in files.values())
        assert first.rows_loaded == total
        assert (second.files_loaded, second.rows_loaded) == (0, 0)
        assert second.files_skipped == len(files)
        assert raw_count(conn) == total


@LIMITS
@given(files=st.dictionaries(st.sampled_from(NAMES), row_lists, min_size=1))
def test_force_reloads_every_file(files: dict[str, list[int]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        stage = FakeStage(folder / "stage")
        for name, terms in files.items():
            stage.put(make_source(folder, terms), now=T0, name=name)
        conn = fresh()
        copy_into(conn, "vendors", stage, ".*", now=T0)
        forced = copy_into(conn, "vendors", stage, ".*", force=True, now=T0)
        total = sum(len(v) for v in files.values())
        assert forced.files_loaded == len(files)
        assert raw_count(conn) == 2 * total


ops: st.SearchStrategy[tuple[str, str, list[int]]] = st.one_of(
    st.tuples(st.just("put"), st.sampled_from(NAMES), row_lists),
    st.tuples(st.just("copy"), st.just(""), st.just([])),
)


@LIMITS
@given(sequence=st.lists(ops, max_size=12))
def test_a_file_loads_once_per_name_and_content(
    sequence: list[tuple[str, str, list[int]]],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        stage = FakeStage(folder / "stage")
        conn = fresh()
        current: dict[str, list[int]] = {}
        loaded: set[tuple[str, tuple[int, ...]]] = set()
        expected_rows = 0
        for step, (op, name, terms) in enumerate(sequence):
            now = T0 + step * timedelta(hours=1)
            if op == "put":
                stage.put(make_source(folder, terms), now=now, name=name)
                current[name] = terms
                continue
            copy_into(conn, "vendors", stage, ".*", now=now)
            for file_name, content in current.items():
                key = (file_name, tuple(content))
                if key not in loaded:
                    loaded.add(key)
                    expected_rows += len(content)
        assert raw_count(conn) == expected_rows
        history = [(r.file_name, r.checksum) for r in load_history(conn, "vendors")]
        assert len(history) == len(set(history))


@LIMITS
@given(days=st.integers(min_value=0, max_value=200))
def test_the_64_day_window(days: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        stage = FakeStage(folder / "stage")
        stage.put(make_source(folder, [1, 2]), now=T0, name="a.csv")
        conn = fresh()
        copy_into(conn, "vendors", stage, ".*", now=T0)
        later = T0 + timedelta(days=days)
        plain = copy_into(conn, "vendors", stage, ".*", now=later)
        expired = days > 64
        assert (plain.files_skipped, plain.files_uncertain) == (
            (0, 1) if expired else (1, 0)
        )
        assert raw_count(conn) == 2
        forced = copy_into(conn, "vendors", stage, ".*", load_uncertain=True, now=later)
        assert forced.rows_loaded == (2 if expired else 0)
        assert raw_count(conn) == (4 if expired else 2)


def write_customers_parquet(path: Path, terms: list[int]) -> None:
    duck = duckdb.connect()
    duck.execute(
        "CREATE TABLE c (customer_id VARCHAR, customer_name VARCHAR, terms_days BIGINT)"
    )
    for number, value in enumerate(terms):
        duck.execute("INSERT INTO c VALUES (?, ?, ?)", [f"C{number}", "Name", value])
    duck.execute(f"COPY c TO '{path}' (FORMAT parquet)")


@LIMITS
@given(vendor_terms=row_lists, customer_terms=row_lists)
def test_parquet_and_two_tables_load_once_each(
    vendor_terms: list[int], customer_terms: list[int]
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        stage = FakeStage(folder / "stage")
        stage.put(make_source(folder, vendor_terms), now=T0, name="v.csv")
        parquet = folder / "c.parquet"
        write_customers_parquet(parquet, customer_terms)
        stage.put(parquet, now=T0)
        conn = fresh()
        for later in [T0, T0 + DAY]:
            copy_into(conn, "vendors", stage, r".*\.csv", now=later)
            copy_into(conn, "customers", stage, r".*\.parquet", now=later)
        assert raw_count(conn) == len(vendor_terms)
        row = conn.execute("SELECT count(*) FROM RAW.customers").fetchone()
        assert row is not None
        assert int(row[0]) == len(customer_terms)
        assert len(load_history(conn, "vendors")) == 1
        assert len(load_history(conn, "customers")) == 1
