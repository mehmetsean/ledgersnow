import errno
import os
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest
from synthbiz.generate import Dataset

import ledgersnow.fake_copy as fake_copy
from ledgersnow.fake_copy import (
    CopyError,
    FakeStage,
    copy_into,
    load_history,
)
from ledgersnow.migrate import apply, load_migrations
from ledgersnow.schema import TABLES

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime.fromtimestamp(1_764_000_000, tz=UTC)
DAY = timedelta(days=1)
VENDORS_HEADER = "vendor_id,vendor_name,category,terms_days\n"


@pytest.fixture()
def conn() -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect()
    apply(connection, load_migrations(ROOT / "sql" / "migrations"))
    return connection


@pytest.fixture()
def stage(tmp_path: Path) -> FakeStage:
    return FakeStage(tmp_path / "stage")


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def vendors_csv(folder: Path, name: str, rows: list[str]) -> Path:
    return write(folder, name, VENDORS_HEADER + "".join(r + "\n" for r in rows))


def count(conn: duckdb.DuckDBPyConnection, table: str) -> int:
    row = conn.execute(f"SELECT count(*) FROM RAW.{table}").fetchone()
    assert row is not None
    return int(row[0])


def test_first_load_reads_rows_and_load_columns(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    src = vendors_csv(
        tmp_path / "src", "v1.csv", ["V1,Acme,tools,30", 'V2,"B, Co",,45']
    )
    stage.put(src, now=T0)
    result = copy_into(conn, "vendors", stage, r"v.*\.csv", now=T0, batch_id="b1")
    assert (result.files_loaded, result.files_skipped, result.rows_loaded) == (1, 0, 2)
    rows = conn.execute(
        "SELECT vendor_id, vendor_name, category, terms_days, _batch_id, "
        "_file_name, _file_row_number, _loaded_at FROM RAW.vendors ORDER BY 1"
    ).fetchall()
    stamp = T0.replace(tzinfo=None)
    assert rows == [
        ("V1", "Acme", "tools", 30, "b1", "v1.csv", 1, stamp),
        ("V2", "B, Co", None, 45, "b1", "v1.csv", 2, stamp),
    ]


def test_second_load_skips_and_row_count_stays(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    second = copy_into(conn, "vendors", stage, ".*", now=T0 + DAY)
    assert (second.files_loaded, second.files_skipped, second.rows_loaded) == (0, 1, 0)
    assert count(conn, "vendors") == 1


def test_changed_content_under_same_name_loads_again(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,2"]), now=T0 + DAY)
    result = copy_into(conn, "vendors", stage, ".*", now=T0 + DAY)
    assert result.files_loaded == 1
    terms = conn.execute("SELECT terms_days FROM RAW.vendors ORDER BY 1").fetchall()
    assert terms == [(1,), (2,)]
    assert len(load_history(conn, "vendors")) == 2


def test_force_loads_again_and_doubles_rows(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1", "V2,B,y,2"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    forced = copy_into(conn, "vendors", stage, ".*", force=True, now=T0)
    assert (forced.files_loaded, forced.rows_loaded) == (1, 2)
    assert count(conn, "vendors") == 4


def test_pattern_selects_files(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    for name in ["a1.csv", "a2.csv", "b1.csv"]:
        stage.put(vendors_csv(tmp_path, name, ["V1,A,x,1"]), now=T0)
    result = copy_into(conn, "vendors", stage, r"a\d\.csv", now=T0)
    assert result.files_loaded == 2
    names = conn.execute("SELECT DISTINCT _file_name FROM RAW.vendors ORDER BY 1")
    assert names.fetchall() == [("a1.csv",), ("a2.csv",)]


def test_history_is_per_table(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    assert load_history(conn, "customers") == []
    records = load_history(conn, "vendors")
    assert [(r.table, r.file_name) for r in records] == [("vendors", "v1.csv")]
    assert records[0].loaded_at == T0.replace(tzinfo=None)


def test_window_boundary_for_load_history(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    inside = copy_into(conn, "vendors", stage, ".*", now=T0 + 64 * DAY)
    assert (inside.files_skipped, inside.files_uncertain) == (1, 0)
    outside = copy_into(
        conn, "vendors", stage, ".*", now=T0 + 64 * DAY + timedelta(seconds=1)
    )
    assert (outside.files_skipped, outside.files_uncertain) == (0, 1)
    assert count(conn, "vendors") == 1


def test_old_file_without_history_is_uncertain_and_loads_on_request(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "old.csv", ["V1,A,x,1"]), now=T0)
    later = T0 + 65 * DAY
    first = copy_into(conn, "vendors", stage, ".*", now=later)
    assert (first.files_loaded, first.files_uncertain) == (0, 1)
    assert count(conn, "vendors") == 0
    second = copy_into(conn, "vendors", stage, ".*", load_uncertain=True, now=later)
    assert (second.files_loaded, second.files_uncertain) == (1, 0)
    assert count(conn, "vendors") == 1


def test_uncertain_ignores_the_age_of_the_first_load(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "old.csv", ["V1,A,x,1"]), now=T0)
    stage.put(vendors_csv(tmp_path, "new.csv", ["V2,B,y,2"]), now=T0 + 60 * DAY)
    later = T0 + 70 * DAY
    first = copy_into(conn, "vendors", stage, "new.csv", now=later - 10 * DAY)
    assert first.files_loaded == 1
    result = copy_into(conn, "vendors", stage, "old.csv", now=later)
    assert (result.files_loaded, result.files_uncertain) == (0, 1)


def test_file_staged_exactly_64_days_ago_is_not_uncertain(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "old.csv", ["V1,A,x,1"]), now=T0)
    result = copy_into(conn, "vendors", stage, ".*", now=T0 + 64 * DAY)
    assert (result.files_loaded, result.files_uncertain) == (1, 0)


def test_aware_times_become_utc(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    zone = timezone(timedelta(hours=5))
    local = datetime(2026, 11, 25, 17, 0, tzinfo=zone)
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=local)
    copy_into(conn, "vendors", stage, ".*", now=local)
    stamp = conn.execute("SELECT _loaded_at FROM RAW.vendors").fetchone()
    assert stamp == (datetime(2026, 11, 25, 12, 0),)
    assert stage.files()[0].staged_at == datetime(2026, 11, 25, 12, 0)
    naive = copy_into(conn, "vendors", stage, ".*", now=datetime(2026, 11, 25, 12, 0))
    assert naive.files_skipped == 1


def test_failure_rolls_back_a_good_file_too(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "a_good.csv", ["V1,A,x,1"]), now=T0)
    stage.put(vendors_csv(tmp_path, "b_bad.csv", ["V2,B,y,abc"]), now=T0)
    with pytest.raises(
        CopyError,
        match=re.escape(
            "copy into vendors failed on b_bad.csv: "
            "Conversion Error: Could not convert string 'abc' to INT64"
        ),
    ):
        copy_into(conn, "vendors", stage, ".*", now=T0)
    assert count(conn, "vendors") == 0
    assert load_history(conn, "vendors") == []


def test_wrong_csv_columns_are_refused(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    write(tmp_path, "w.csv", "vendor_id,name,category,terms_days\nV1,A,x,1\n")
    stage.put(tmp_path / "w.csv", now=T0)
    message = (
        "columns of w.csv do not match vendors: expected "
        "vendor_id,vendor_name,category,terms_days, "
        "found vendor_id,name,category,terms_days"
    )
    with pytest.raises(CopyError, match=re.escape(message)):
        copy_into(conn, "vendors", stage, ".*", now=T0)
    assert count(conn, "vendors") == 0


def test_empty_csv_is_refused(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(write(tmp_path, "e.csv", ""), now=T0)
    message = (
        "columns of e.csv do not match vendors: expected "
        "vendor_id,vendor_name,category,terms_days, found "
    )
    with pytest.raises(CopyError, match=re.escape(message)):
        copy_into(conn, "vendors", stage, ".*", now=T0)


def write_parquet(path: Path, header: list[str]) -> Path:
    cols = ", ".join(f"{5 if c == 'terms_days' else repr('x')} AS {c}" for c in header)
    duck = duckdb.connect()
    duck.execute(f"COPY (SELECT {cols}) TO '{path}' (FORMAT parquet)")
    return path


def test_parquet_columns_must_match_schema(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    columns = list(TABLES["customers"].columns)
    stage.put(write_parquet(tmp_path / "good.parquet", columns), now=T0)
    stage.put(write_parquet(tmp_path / "bad.parquet", columns[::-1]), now=T0)
    result = copy_into(conn, "customers", stage, "good.*", now=T0)
    assert result.files_loaded == 1
    message = (
        "columns of bad.parquet do not match customers: expected "
        "customer_id,customer_name,terms_days, "
        "found terms_days,customer_name,customer_id"
    )
    with pytest.raises(CopyError, match=re.escape(message)):
        copy_into(conn, "customers", stage, "bad.*", now=T0)


def test_unknown_table(conn: duckdb.DuckDBPyConnection, stage: FakeStage) -> None:
    with pytest.raises(CopyError, match=re.escape("unknown table: nope")):
        copy_into(conn, "nope", stage, ".*", now=T0)


def test_bad_pattern(conn: duckdb.DuckDBPyConnection, stage: FakeStage) -> None:
    with pytest.raises(
        CopyError, match=re.escape("bad pattern: missing ), unterminated subpattern")
    ):
        copy_into(conn, "vendors", stage, "(", now=T0)


def test_missing_raw_table_is_a_clean_error(stage: FakeStage, tmp_path: Path) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    bare = duckdb.connect()
    with pytest.raises(
        CopyError, match=re.escape("copy into vendors failed on v1.csv: ")
    ):
        copy_into(bare, "vendors", stage, ".*", now=T0)


def test_put_refuses_bad_names_and_formats(stage: FakeStage, tmp_path: Path) -> None:
    src = vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"])
    with pytest.raises(CopyError, match=re.escape("bad stage file name: ../x.csv")):
        stage.put(src, now=T0, name="../x.csv")
    with pytest.raises(
        CopyError, match=re.escape("no file format for stage file: v1.json")
    ):
        stage.put(src, now=T0, name="v1.json")


def test_put_refuses_bad_sources(
    stage: FakeStage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(
        CopyError,
        match=re.escape("cannot read source file nope.csv: No such file or directory"),
    ):
        stage.put(tmp_path / "nope.csv", now=T0)
    folder = tmp_path / "dir.csv"
    folder.mkdir()
    with pytest.raises(
        CopyError, match=re.escape("source is not a regular file: dir.csv")
    ):
        stage.put(folder, now=T0)
    real = vendors_csv(tmp_path, "real.csv", ["V1,A,x,1"])
    (tmp_path / "link.csv").symlink_to(real)
    with pytest.raises(
        CopyError, match=re.escape("source is not a regular file: link.csv")
    ):
        stage.put(tmp_path / "link.csv", now=T0)
    big = vendors_csv(tmp_path, "big.csv", ["V1,A,x,1"])
    monkeypatch.setattr(fake_copy, "MAX_FILE_BYTES", 10)
    with pytest.raises(CopyError, match=re.escape("source file is too large: big.csv")):
        stage.put(big, now=T0)


def test_put_overwrites_and_lists_sorted(stage: FakeStage, tmp_path: Path) -> None:
    stage.put(vendors_csv(tmp_path, "b.csv", ["V1,A,x,1"]), now=T0)
    stage.put(vendors_csv(tmp_path, "a.csv", ["V1,A,x,1"]), now=T0)
    first = stage.files()[1]
    again = stage.put(vendors_csv(tmp_path, "b.csv", ["V1,A,x,2"]), now=T0 + DAY)
    assert [f.name for f in stage.files()] == ["a.csv", "b.csv"]
    assert again.checksum != first.checksum
    assert again.staged_at == (T0 + DAY).replace(tzinfo=None)


def test_put_refuses_a_link_at_the_staged_name(
    stage: FakeStage, tmp_path: Path
) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    (stage.folder / "v.csv").symlink_to(victim)
    src = vendors_csv(tmp_path, "v.csv", ["V1,A,x,1"])
    with pytest.raises(
        CopyError, match=re.escape("stage file is not a regular file: v.csv")
    ):
        stage.put(src, now=T0)
    assert victim.read_text(encoding="utf-8") == "keep"
    assert stage.files() == []


def test_put_refuses_a_folder_or_a_pipe_at_the_staged_name(
    stage: FakeStage, tmp_path: Path
) -> None:
    src = vendors_csv(tmp_path, "v.csv", ["V1,A,x,1"])
    (stage.folder / "d.csv").mkdir()
    with pytest.raises(
        CopyError, match=re.escape("stage file is not a regular file: d.csv")
    ):
        stage.put(src, now=T0, name="d.csv")
    os.mkfifo(stage.folder / "q.csv")
    with pytest.raises(
        CopyError,
        match=re.escape(f"cannot write stage file q.csv: {os.strerror(errno.ENXIO)}"),
    ):
        stage.put(src, now=T0, name="q.csv")
    os.mkfifo(stage.folder / "p.csv")
    reader = os.open(stage.folder / "p.csv", os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(
            CopyError, match=re.escape("stage file is not a regular file: p.csv")
        ):
            stage.put(src, now=T0, name="p.csv")
    finally:
        os.close(reader)
    assert stage.files() == []


def test_put_writes_shorter_data_over_a_longer_file(
    stage: FakeStage, tmp_path: Path
) -> None:
    long = stage.put(vendors_csv(tmp_path, "v.csv", ["V1,A,x,1"] * 5), now=T0)
    short = stage.put(vendors_csv(tmp_path, "v.csv", ["V1,A,x,1"]), now=T0)
    assert short.path.read_text(encoding="utf-8") == VENDORS_HEADER + "V1,A,x,1\n"
    assert short.checksum != long.checksum


def test_real_csv_output_loads_every_table(
    conn: duckdb.DuckDBPyConnection,
    stage: FakeStage,
    source_dir: Path,
    dataset: Dataset,
) -> None:
    for name in TABLES:
        stage.put(source_dir / f"{name}.csv", now=T0)
    for name in TABLES:
        copy_into(conn, name, stage, rf"{name}\.csv", now=T0)
        expected = len(dataset.tables[name])
        assert expected > 0
        assert count(conn, name) == expected, name


def test_real_parquet_output_loads_every_table(
    conn: duckdb.DuckDBPyConnection,
    stage: FakeStage,
    parquet_dir: Path,
    dataset: Dataset,
) -> None:
    for name in TABLES:
        stage.put(parquet_dir / f"{name}.parquet", now=T0)
    for name in TABLES:
        copy_into(conn, name, stage, rf"{name}\.parquet", now=T0)
        assert count(conn, name) == len(dataset.tables[name]), name


def test_parquet_and_csv_give_the_same_journal_lines(
    stage: FakeStage, source_dir: Path, parquet_dir: Path
) -> None:
    results = []
    for folder, suffix in [(source_dir, "csv"), (parquet_dir, "parquet")]:
        connection = duckdb.connect()
        apply(connection, load_migrations(ROOT / "sql" / "migrations"))
        own = FakeStage(folder / "stage")
        own.put(folder / f"journal_lines.{suffix}", now=T0)
        copy_into(connection, "journal_lines", own, ".*", now=T0)
        cols = ", ".join(TABLES["journal_lines"].columns)
        rows = connection.execute(
            f"SELECT {cols} FROM RAW.journal_lines ORDER BY line_id"
        ).fetchall()
        results.append([tuple(None if v == "" else v for v in row) for row in rows])
    assert len(results[0]) > 0
    assert results[0] == results[1]


def test_journal_line_totals_match_an_independent_sum(
    conn: duckdb.DuckDBPyConnection,
    stage: FakeStage,
    source_dir: Path,
    dataset: Dataset,
) -> None:
    stage.put(source_dir / "journal_lines.csv", now=T0)
    copy_into(conn, "journal_lines", stage, ".*", now=T0)
    row = conn.execute(
        "SELECT sum(debit_cents), sum(credit_cents) FROM RAW.journal_lines"
    )
    debit = sum(int(r["debit_cents"]) for r in dataset.tables["journal_lines"])
    credit = sum(int(r["credit_cents"]) for r in dataset.tables["journal_lines"])
    assert row.fetchone() == (debit, credit)
    assert debit > 0


def test_sql_formats_match_the_python_names() -> None:
    text = (ROOT / "sql" / "migrations" / "V003__stage_and_file_formats.sql").read_text(
        encoding="utf-8"
    )
    found = re.findall(r"CREATE FILE FORMAT IF NOT EXISTS RAW\.(\w+)", text)
    assert [f.upper() for f in found] == list(fake_copy.FILE_FORMATS.values())


def test_copy_and_pipe_sql_use_the_schema_columns() -> None:
    expected = list(TABLES["journal_lines"].columns)
    files = [
        ROOT / "sql" / "load" / "copy_journal_lines.sql",
        ROOT / "sql" / "migrations" / "V004__journal_lines_pipe.sql",
    ]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "_batch_id" not in text, path.name
        lists = re.findall(r"COPY INTO RAW\.journal_lines \((.*?)\)\s*FROM", text, re.S)
        assert lists, path.name
        for found in lists:
            names = [n.strip() for n in found.split(",")]
            assert names[:13] == expected, path.name
            assert names[13:] == ["_file_name", "_file_row_number", "_loaded_at"]
    parquet = files[0].read_text(encoding="utf-8").split("PARQUET")[0]
    assert all(f"$1:{c}" in parquet for c in expected)


def test_open_transaction_is_a_clean_error(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    conn.execute("BEGIN")
    with pytest.raises(
        CopyError,
        match=re.escape(
            "copy into vendors needs its own transaction: close the open one first"
        ),
    ):
        copy_into(conn, "vendors", stage, ".*", now=T0)
    conn.execute("ROLLBACK")
    assert count(conn, "vendors") == 0


def test_empty_string_in_parquet_stays_empty_and_csv_gives_null(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    path = tmp_path / "p.parquet"
    select = (
        "SELECT 'V1' AS vendor_id, 'A' AS vendor_name, '' AS category, 5 AS terms_days"
    )
    duckdb.connect().execute(f"COPY ({select}) TO '{path}' (FORMAT parquet)")
    stage.put(path, now=T0)
    stage.put(vendors_csv(tmp_path, "v2.csv", ["V2,B,,6"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    rows = conn.execute("SELECT vendor_id, category FROM RAW.vendors ORDER BY 1")
    assert rows.fetchall() == [("V1", ""), ("V2", None)]


def test_batch_id_is_set_or_null(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "a.csv", ["V1,A,x,1"]), now=T0)
    stage.put(vendors_csv(tmp_path, "b.csv", ["V2,B,y,2"]), now=T0)
    copy_into(conn, "vendors", stage, "a.csv", now=T0, batch_id="b7")
    copy_into(conn, "vendors", stage, "b.csv", now=T0)
    rows = conn.execute("SELECT vendor_id, _batch_id FROM RAW.vendors ORDER BY 1")
    assert rows.fetchall() == [("V1", "b7"), ("V2", None)]


def test_file_row_numbers_follow_file_order(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    rows = [f"V{n:05d},N,x,{n % 100}" for n in range(5000)]
    stage.put(vendors_csv(tmp_path, "big.csv", rows), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    found = conn.execute(
        "SELECT vendor_id, _file_row_number FROM RAW.vendors ORDER BY 2"
    ).fetchall()
    assert found == [(f"V{n:05d}", n + 1) for n in range(5000)]


def test_loaded_70_days_ago_but_restaged_recently_loads_again(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    src = vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"])
    stage.put(src, now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    stage.put(src, now=T0 + 69 * DAY)
    result = copy_into(conn, "vendors", stage, ".*", now=T0 + 70 * DAY)
    assert (result.files_loaded, result.files_skipped, result.files_uncertain) == (
        1,
        0,
        0,
    )
    assert count(conn, "vendors") == 2


def test_staged_over_64_days_ago_but_loaded_in_window_is_skipped(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0 + 60 * DAY)
    result = copy_into(conn, "vendors", stage, ".*", now=T0 + 66 * DAY)
    assert (result.files_loaded, result.files_skipped, result.files_uncertain) == (
        0,
        1,
        0,
    )
    assert count(conn, "vendors") == 1


def test_naive_time_is_read_as_utc(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    naive = datetime(2026, 11, 25, 12, 0)
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=naive)
    copy_into(conn, "vendors", stage, ".*", now=naive)
    aware = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
    assert stage.files()[0].staged_at == naive
    assert load_history(conn, "vendors")[0].loaded_at == naive
    assert copy_into(conn, "vendors", stage, ".*", now=aware).files_skipped == 1


def test_forced_reload_adds_a_second_history_row_for_the_same_file(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "v1.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, ".*", now=T0)
    copy_into(conn, "vendors", stage, ".*", force=True, now=T0 + DAY)
    records = load_history(conn, "vendors")
    assert [(r.file_name, r.loaded_at) for r in records] == [
        ("v1.csv", T0.replace(tzinfo=None)),
        ("v1.csv", (T0 + DAY).replace(tzinfo=None)),
    ]
    assert records[0].checksum == records[1].checksum


def test_failure_after_a_good_load_keeps_earlier_history(
    conn: duckdb.DuckDBPyConnection, stage: FakeStage, tmp_path: Path
) -> None:
    stage.put(vendors_csv(tmp_path, "a.csv", ["V1,A,x,1"]), now=T0)
    copy_into(conn, "vendors", stage, "a.csv", now=T0, batch_id="first")
    rows_before = conn.execute("SELECT * FROM RAW.vendors ORDER BY 1").fetchall()
    history_before = load_history(conn, "vendors")
    stage.put(vendors_csv(tmp_path, "b.csv", ["V2,B,y,2"]), now=T0 + DAY)
    stage.put(vendors_csv(tmp_path, "c.csv", ["V3,C,y,bad"]), now=T0 + DAY)
    with pytest.raises(CopyError, match="failed on c.csv"):
        copy_into(conn, "vendors", stage, ".*", now=T0 + DAY)
    assert (
        conn.execute("SELECT * FROM RAW.vendors ORDER BY 1").fetchall() == rows_before
    )
    assert load_history(conn, "vendors") == history_before
    assert history_before[0].file_name == "a.csv"
