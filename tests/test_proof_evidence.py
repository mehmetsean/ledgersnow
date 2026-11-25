import json
import os
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.proof.evidence import (
    FILE_NAMES,
    MAX_ROWS,
    EvidenceError,
    Scrubber,
    StatementResult,
    StepResult,
    cell,
    clean,
    render_json,
    results_text,
    screenshots_text,
    write_evidence,
)

STAMP = datetime(2026, 11, 25, 10, 15, 30, tzinfo=UTC)
FILES = {name: f"content of {name}\n" for name in FILE_NAMES}
LABELS = {"<ACCOUNT>": "xy12345", "<USER>": "bob_the_tester", "<REGION>": "eu-west-9"}


def test_clean_escapes_and_cuts() -> None:
    assert clean("a\nb\x00c" + chr(0x202E) + "d") == "a\\nb\\x00c\\u202ed"
    assert clean("x" * 600) == "x" * 500
    assert clean("abcdef", 3) == "abc"


def test_cell_values() -> None:
    assert cell(None) is None
    assert cell(True) is True
    assert cell(7) == 7
    assert cell(1.5) == 1.5
    assert cell(10**18) == "1000000000000000000"
    assert cell(float("nan")) == "nan"
    assert cell(float("inf")) == "inf"
    assert cell(Decimal("1.50")) == "1.50"
    assert cell(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05"
    assert cell(b"ab") == "b'ab'"
    assert cell("x" * 300) == "x" * 200


def test_scrubber_replaces_each_value() -> None:
    scrub = Scrubber(LABELS)
    text = "XY12345 logged in as Bob_The_Tester in eu-west-9, again xy12345"
    want = "<ACCOUNT> logged in as <USER> in <REGION>, again <ACCOUNT>"
    assert scrub.text(text) == want
    assert not scrub.leaks(want)
    assert scrub.leaks("hello xy12345")


def test_scrubber_short_value_needs_word_edges() -> None:
    scrub = Scrubber({"<USER>": "bo"})
    assert (
        scrub.text("bo and boat and bo_x and bo.")
        == "<USER> and boat and bo_x and <USER>."
    )


def test_scrubber_longest_value_goes_first() -> None:
    scrub = Scrubber({"<ACCOUNT>": "org-acct1", "<REGION>": "org"})
    assert scrub.text("org-acct1 org") == "<ACCOUNT> <REGION>"


def test_scrubber_ignores_empty_values_and_handles_escapes() -> None:
    scrub = Scrubber({"<USER>": "", "<REGION>": "région"})
    assert scrub.text("keep this") == "keep this"
    assert scrub.text("in r\\xe9gion and région") == "in <REGION> and <REGION>"


def test_scrubber_takes_several_values_for_one_label() -> None:
    scrub = Scrubber(
        {"<ACCOUNT>": ["xy12345.eu-west-9", "xy12345"], "<USER>": "bob_the_tester"}
    )
    assert scrub.text("xy12345.eu-west-9 and xy12345 and bob_the_tester") == (
        "<ACCOUNT> and <ACCOUNT> and <USER>"
    )


def test_scrubber_data_walks_keys_lists_and_leaves_numbers() -> None:
    scrub = Scrubber(LABELS)
    data = {"xy12345": ["bob_the_tester", 5, None, {"k": "eu-west-9"}]}
    assert scrub.data(data) == {"<ACCOUNT>": ["<USER>", 5, None, {"k": "<REGION>"}]}


@given(st.from_regex(r"[A-Za-z0-9.\-]{4,20}", fullmatch=True))
def test_scrubber_removes_any_long_value(value: str) -> None:
    scrub = Scrubber({"<USER>": value})
    assert scrub.text(f"x {value} y") == "x <USER> y"
    assert scrub.text(f"x {value.upper()} y") == "x <USER> y"


def test_render_json_refuses_a_value_that_survives() -> None:
    scrub = Scrubber({"<USER>": "123456"})
    with pytest.raises(
        EvidenceError,
        match="evidence still holds a private value after scrubbing",
    ):
        render_json({"n": 123456}, scrub)


def one_step() -> StepResult:
    rows = tuple((n, f"row {n}") for n in range(60))
    return StepResult(
        name="demo",
        role="ACCOUNTADMIN",
        status="error",
        statements=(StatementResult("SELECT 1", 60, rows),),
        error="failed for bob_the_tester\nline two",
        elapsed_seconds=1.23456,
    )


def test_results_text_hand_derived() -> None:
    text = results_text(
        [one_step()], "0A1B2C3D", STAMP, {"2025-01": 7}, Scrubber(LABELS)
    )
    data: dict[str, Any] = json.loads(text)
    assert data["token"] == "0A1B2C3D"
    assert data["started_utc"] == "2026-11-25T10:15:30Z"
    assert data["expected_journal_lines"] == {"2025-01": 7}
    assert "Synthetic data only" in data["notice"]
    assert "All rights reserved" in data["notice"]
    (step,) = data["steps"]
    assert step["name"] == "demo"
    assert step["role"] == "ACCOUNTADMIN"
    assert step["status"] == "error"
    assert step["elapsed_seconds"] == 1.235
    assert step["error"] == "failed for <USER>\\nline two"
    (statement,) = step["statements"]
    assert statement["sql"] == "SELECT 1"
    assert statement["row_count"] == 60
    assert len(statement["rows"]) == MAX_ROWS == 50
    assert statement["rows"][0] == [0, "row 0"]
    assert statement["rows"][49] == [49, "row 49"]


def test_results_text_with_no_steps() -> None:
    data = json.loads(results_text([], "0A1B2C3D", STAMP, {}, Scrubber(LABELS)))
    assert data["steps"] == []


def test_screenshots_text_lists_seven_items() -> None:
    lines = screenshots_text().splitlines()
    numbered = [x for x in lines if x[:1].isdigit()]
    assert [x.split(".")[0] for x in numbered] == [str(n) for n in range(1, 8)]
    assert "All rights reserved" in screenshots_text()


def test_write_evidence_writes_three_files(tmp_path: Path) -> None:
    base = tmp_path / "evidence"
    final = write_evidence(base, STAMP, FILES)
    assert final == base / "20261125T101530Z"
    assert sorted(p.name for p in final.iterdir()) == sorted(FILE_NAMES)
    for name in FILE_NAMES:
        assert (final / name).read_text(encoding="utf-8") == FILES[name]
    assert [p.name for p in base.iterdir()] == ["20261125T101530Z"]


def test_write_evidence_names_time_in_utc(tmp_path: Path) -> None:
    zone = timezone(timedelta(hours=3))
    final = write_evidence(tmp_path / "e", STAMP.astimezone(zone), FILES)
    assert final.name == "20261125T101530Z"


def test_write_evidence_refuses_naive_time(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="evidence time must be timezone aware"):
        write_evidence(tmp_path / "e", datetime(2026, 1, 1), FILES)


def test_write_evidence_refuses_other_file_sets(tmp_path: Path) -> None:
    short = {k: v for k, v in FILES.items() if k != "results.json"}
    extra = {**FILES, "more.txt": "x"}
    for files in (short, extra):
        with pytest.raises(
            EvidenceError, match="evidence needs exactly the three known files"
        ):
            write_evidence(tmp_path / "e", STAMP, files)
    assert not (tmp_path / "e").exists()


def test_write_evidence_refuses_an_existing_run_folder(tmp_path: Path) -> None:
    base = tmp_path / "e"
    final = write_evidence(base, STAMP, FILES)
    changed = {k: "new" for k in FILES}
    with pytest.raises(
        EvidenceError, match="evidence folder already exists: 20261125T101530Z"
    ):
        write_evidence(base, STAMP, changed)
    assert (final / "results.json").read_text(encoding="utf-8") == FILES["results.json"]


def test_write_evidence_refuses_a_linked_base(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "e"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(EvidenceError, match="evidence folder is not a plain folder"):
        write_evidence(link, STAMP, FILES)
    assert list(real.iterdir()) == []


def test_write_evidence_refuses_a_linked_parent(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(EvidenceError, match="evidence parent is not a plain folder"):
        write_evidence(link / "e", STAMP, FILES)
    assert list(real.iterdir()) == []


def test_write_evidence_refuses_a_file_as_base(tmp_path: Path) -> None:
    base = tmp_path / "e"
    base.write_text("x", encoding="utf-8")
    with pytest.raises(EvidenceError, match="evidence folder is not a plain folder"):
        write_evidence(base, STAMP, FILES)
    assert base.read_text(encoding="utf-8") == "x"


def test_write_evidence_missing_parent(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="cannot read evidence parent"):
        write_evidence(tmp_path / "missing" / "e", STAMP, FILES)


def test_write_evidence_keeps_an_old_temp_folder(tmp_path: Path) -> None:
    base = tmp_path / "e"
    old = base / ".tmp-20261125T101530Z"
    old.mkdir(parents=True)
    (old / "results.json").write_text("old", encoding="utf-8")
    with pytest.raises(FileExistsError):
        write_evidence(base, STAMP, FILES)
    assert (old / "results.json").read_text(encoding="utf-8") == "old"
    assert not (base / "20261125T101530Z").exists()


def test_failed_write_leaves_no_mixed_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "e"
    real_open = os.open
    calls: list[str] = []

    def failing_open(path: Any, flags: int, mode: int = 0o777) -> int:
        calls.append(str(path))
        if len(calls) == 2:
            raise OSError("disk full")
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", failing_open)
    with pytest.raises(OSError, match="disk full"):
        write_evidence(base, STAMP, FILES)
    assert len(calls) == 2
    assert list(base.iterdir()) == []


def test_failed_move_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "e"

    def failing_rename(src: Any, dst: Any) -> None:
        raise OSError("no move")

    monkeypatch.setattr(os, "rename", failing_rename)
    with pytest.raises(OSError, match="no move"):
        write_evidence(base, STAMP, FILES)
    assert list(base.iterdir()) == []
