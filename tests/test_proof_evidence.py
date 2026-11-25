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
    NO_SCRUB,
    EvidenceError,
    Scrubber,
    StatementResult,
    StepResult,
    cell,
    check_evidence_dir,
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
    assert clean("a\nb\x00c" + chr(0x202E) + "d", NO_SCRUB) == "a\\nb\\x00c\\u202ed"
    assert clean("x" * 600, NO_SCRUB) == "x" * 500
    assert clean("abcdef", NO_SCRUB, 3) == "abc"


def test_clean_scrubs_before_it_cuts() -> None:
    scrub = Scrubber(LABELS)
    for pad in range(490, 500):
        text = "x" * pad + "xy12345 and more"
        out = clean(text, scrub)
        assert len(out) == 500
        assert "xy1" not in out
        assert out == ("x" * pad + "<ACCOUNT> and more")[:500]
    assert clean("x" * 496 + "xy12345", scrub).endswith("xxxx<ACC")
    assert clean("a" * 3 + "xy12345", scrub, 5) == "aaa<A"


def test_cell_values() -> None:
    assert cell(None, NO_SCRUB) is None
    assert cell(True, NO_SCRUB) is True
    assert cell(7, NO_SCRUB) == 7
    assert cell(1.5, NO_SCRUB) == 1.5
    assert cell(10**18, NO_SCRUB) == "1000000000000000000"
    assert cell(float("nan"), NO_SCRUB) == "nan"
    assert cell(float("inf"), NO_SCRUB) == "inf"
    assert cell(Decimal("1.50"), NO_SCRUB) == "1.50"
    assert cell(datetime(2026, 1, 2, 3, 4, 5), NO_SCRUB) == "2026-01-02T03:04:05"
    assert cell(b"ab", NO_SCRUB) == "b'ab'"
    assert cell("x" * 300, NO_SCRUB) == "x" * 200
    assert cell("x" * 198 + "xy12345", Scrubber(LABELS)) == "x" * 198 + "<A"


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


def test_scrubber_short_value_boundary_is_four_characters() -> None:
    three = Scrubber({"<U>": "abc"})
    assert three.text("xabcx abc_ abc") == "xabcx abc_ <U>"
    four = Scrubber({"<U>": "abcd"})
    assert four.text("xabcdx abcd_ abcd") == "x<U>x <U>_ <U>"


def test_scrubber_skips_trivial_values() -> None:
    assert Scrubber({"<HOME>": "/"}).text("a/b/c / d") == "a/b/c / d"
    assert Scrubber({"<HOME>": ".."}).text("a..b") == "a..b"
    assert Scrubber({"<USER>": "a"}).text("a b") == "a b"
    assert not Scrubber({"<HOME>": "/"}).leaks("/ and /")
    assert Scrubber({"<HOME>": "/home/u"}).text("/home/u/x") == "<HOME>/x"


def test_a_value_equal_to_a_label_word_does_not_break_the_output() -> None:
    scrub = Scrubber({"<ACCOUNT>": "xy12345", "<USER>": "account"})
    data = {"account": "xy12345", "note": "user account xy12345"}
    text = render_json(data, scrub)
    assert json.loads(text) == {"<USER>": "<ACCOUNT>", "note": "user <USER> <ACCOUNT>"}
    both = Scrubber({"<ACCOUNT>": "acct1234", "<USER>": "user"})
    assert json.loads(render_json({"k": "acct1234 user"}, both)) == {
        "k": "<ACCOUNT> <USER>"
    }
    assert not both.leaks("<ACCOUNT> <USER>")
    assert both.leaks("<ACCOUNT> acct1234")


def test_scrubber_makes_one_pass() -> None:
    scrub = Scrubber({"<ACCOUNT>": "ac", "<USER>": "<ACCOUNT>"})
    assert scrub.text("ac and <ACCOUNT>") == "<ACCOUNT> and <USER>"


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


@given(
    st.from_regex(r"[A-Za-z0-9.\-]{4,20}", fullmatch=True).filter(
        lambda v: any(c.isalnum() for c in v)
    )
)
def test_scrubber_removes_any_long_value(value: str) -> None:
    scrub = Scrubber({"<USER>": value})
    assert scrub.text(f"x {value} y") == "x <USER> y"
    assert scrub.text(f"x {value.upper()} y") == "x <USER> y"


def test_render_json_refuses_not_a_number() -> None:
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="not JSON compliant"):
            render_json({"n": bad}, Scrubber(LABELS))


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
        [one_step()],
        "0A1B2C3D",
        STAMP,
        {"2025-01": 7},
        Scrubber(LABELS),
        ["SHOW ROLES: left for bob_the_tester"],
        True,
    )
    data: dict[str, Any] = json.loads(text)
    assert data["token"] == "0A1B2C3D"
    assert data["started_utc"] == "2026-11-25T10:15:30Z"
    assert data["expected_journal_lines"] == {"2025-01": 7}
    assert data["interrupted"] is True
    assert data["left_behind"] == ["SHOW ROLES: left for <USER>"]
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


def test_a_long_error_is_scrubbed_before_it_is_cut() -> None:
    step = StepResult("s", "R", "error", error="x" * 496 + "xy12345")
    rows = (("y" * 198 + "bob_the_tester",),)
    step2 = StepResult("t", "R", "ok", (StatementResult("S", 1, rows),))
    text = results_text(
        [step, step2], "0A1B2C3D", STAMP, {}, Scrubber(LABELS), [], False
    )
    data = json.loads(text)
    assert data["steps"][0]["error"] == "x" * 496 + "<ACC"
    assert data["steps"][1]["statements"][0]["rows"] == [["y" * 198 + "<U"]]
    assert "xy1" not in text and "bob" not in text


def test_results_text_with_no_steps() -> None:
    text = results_text([], "0A1B2C3D", STAMP, {}, Scrubber(LABELS), [], False)
    data = json.loads(text)
    assert data["steps"] == []
    assert data["left_behind"] == []
    assert data["interrupted"] is False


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


def test_write_evidence_allows_a_linked_parent(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    final = write_evidence(link / "e", STAMP, FILES)
    assert (real / "e" / "20261125T101530Z" / "results.json").is_file()
    assert final == link / "e" / "20261125T101530Z"


def test_write_evidence_refuses_a_parent_that_is_a_file(tmp_path: Path) -> None:
    (tmp_path / "f").write_text("x", encoding="utf-8")
    with pytest.raises(EvidenceError, match="evidence parent is not a plain folder"):
        write_evidence(tmp_path / "f" / "e", STAMP, FILES)


def test_write_evidence_refuses_a_linked_final_folder(tmp_path: Path) -> None:
    base = tmp_path / "e"
    base.mkdir()
    (tmp_path / "real").mkdir()
    (base / "20261125T101530Z").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(EvidenceError, match="evidence folder already exists"):
        write_evidence(base, STAMP, FILES)
    assert list((tmp_path / "real").iterdir()) == []


def test_check_evidence_dir_changes_nothing(tmp_path: Path) -> None:
    base = tmp_path / "e"
    assert check_evidence_dir(base, STAMP) == base / "20261125T101530Z"
    assert not base.exists()
    base.mkdir()
    (base / "20261125T101530Z").mkdir()
    with pytest.raises(EvidenceError, match="already exists"):
        check_evidence_dir(base, STAMP)
    with pytest.raises(EvidenceError, match="timezone aware"):
        check_evidence_dir(base, datetime(2026, 1, 1))


def test_evidence_files_are_private(tmp_path: Path) -> None:
    final = write_evidence(tmp_path / "e", STAMP, FILES)
    for name in FILE_NAMES:
        assert (final / name).stat().st_mode & 0o777 == 0o600


def test_evidence_files_are_opened_with_exclusive_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flags_seen: list[int] = []
    real_open = os.open

    def spy(path: Any, flags: int, mode: int = 0o777) -> int:
        flags_seen.append(flags)
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", spy)
    write_evidence(tmp_path / "e", STAMP, FILES)
    assert len(flags_seen) == 3
    for flags in flags_seen:
        assert flags & os.O_EXCL and flags & os.O_CREAT and flags & os.O_NOFOLLOW


def test_an_existing_evidence_file_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "e"
    work = base / ".tmp-20261125T101530Z"
    work.mkdir(parents=True)
    (work / "results.json").write_text("old", encoding="utf-8")
    real_mkdir = Path.mkdir

    def forgiving(self: Path, *args: Any, **kwargs: Any) -> None:
        real_mkdir(self, *args, **{**kwargs, "exist_ok": True})

    monkeypatch.setattr(Path, "mkdir", forgiving)
    with pytest.raises(FileExistsError):
        write_evidence(base, STAMP, FILES)
    assert (work / "results.json").read_text(encoding="utf-8") == "old"
    assert not (base / "20261125T101530Z").exists()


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
