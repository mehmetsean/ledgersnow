import csv
import os
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"
sys.path.insert(0, str(DEMO))

import report  # noqa: E402
import run_local  # noqa: E402
from report import Facts, Feature, PeriodRow, RoleRow  # noqa: E402

VOID = {"meta", "br", "hr", "img", "link", "input"}
VIEWER_SOURCES = {"AP_INVOICE", "AP_PAYMENT", "AR_INVOICE", "AR_RECEIPT"}


class Balanced(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.tags: list[str] = []
        self.problems: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            self.problems.append(tag)


def parsed(text: str) -> Balanced:
    parser = Balanced()
    parser.feed(text)
    parser.close()
    assert parser.problems == []
    assert parser.stack == []
    return parser


def read_lines(source: Path) -> list[dict[str, str]]:
    with (source / "journal_lines.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> Facts:
    return run_local.collect(tmp_path_factory.mktemp("demo_clean"), planted=False)


@pytest.fixture(scope="module")
def planted(tmp_path_factory: pytest.TempPathFactory) -> Facts:
    return run_local.collect(tmp_path_factory.mktemp("demo_planted"), planted=True)


def test_clean_run_counts_match_the_source(clean: Facts, source_dir: Path) -> None:
    rows = read_lines(source_dir)
    per_period: dict[str, int] = {}
    for row in rows:
        per_period[row["period"]] = per_period.get(row["period"], 0) + 1
    assert len(per_period) == 3
    assert [b.rows_loaded for b in clean.batches] == [
        per_period[p] for p in sorted(per_period)
    ]
    assert all(b.files_loaded == 1 for b in clean.batches)
    assert clean.reload_files_loaded == 0
    assert clean.core_rows == len(rows) > 0
    first = per_period[sorted(per_period)[0]]
    assert clean.forced_raw_rows == len(rows) + first
    assert [(p.period, p.lines) for p in clean.periods] == [
        (p, per_period[p]) for p in sorted(per_period)
    ]


def test_clean_run_balances_in_every_period(clean: Facts, source_dir: Path) -> None:
    for period in clean.periods:
        assert period.debit_cents == period.credit_cents > 0
    rows = read_lines(source_dir)
    debit = sum(int(r["debit_cents"]) for r in rows)
    assert sum(p.debit_cents for p in clean.periods) == debit


def test_roles_see_what_the_policies_say(clean: Facts, source_dir: Path) -> None:
    rows = read_lines(source_dir)
    viewer_rows = [r for r in rows if r["source_type"] in VIEWER_SOURCES]
    assert 0 < len(viewer_rows) < len(rows)
    by_role = {r.role: r for r in clean.roles}
    assert list(by_role) == ["LEDGER_LOADER", "LEDGER_ANALYST", "LEDGER_VIEWER"]
    loader, analyst, viewer = by_role.values()
    assert (loader.rows_seen, loader.masked_rows) == (len(rows), len(rows))
    assert (analyst.rows_seen, analyst.masked_rows) == (len(rows), 0)
    assert (viewer.rows_seen, viewer.masked_rows) == (
        len(viewer_rows),
        len(viewer_rows),
    )
    assert loader.sample == (run_local.MASK,)
    users = sorted({r["created_by"] for r in rows})
    assert analyst.sample == tuple(users[:3])


def test_planted_entry_shows_one_difference(planted: Facts, source_dir: Path) -> None:
    rows = read_lines(source_dir)
    assert planted.core_rows == len(rows) + 1
    diffs = [p.debit_cents - p.credit_cents for p in planted.periods]
    assert diffs == [0, 0, 12_345]
    assert planted.batches[-1].name == "journal_lines_planted.csv"
    assert planted.batches[-1].rows_loaded == 1
    assert planted.planted is True


def snowpark_installed() -> bool:
    try:
        import snowflake.snowpark  # noqa: F401
    except ImportError:
        if os.environ.get("CI"):
            raise
        return False
    return True


def test_snowpark_summary_is_hand_derived(planted: Facts, source_dir: Path) -> None:
    if not snowpark_installed():
        pytest.skip("install the dev extra: it holds the Snowpark local testing extra")
    everything = read_lines(source_dir)
    last = sorted({r["period"] for r in everything})[-1]
    rows = [r for r in everything if r["period"] == last]
    debit = sum(int(r["debit_cents"]) for r in rows) + 12_345
    credit = sum(int(r["credit_cents"]) for r in rows)
    assert planted.reconcile == (
        f"period {last}: {len(rows) + 1} lines, debit {debit}, "
        f"credit {credit}, difference {debit - credit}"
    )


def test_aging_examples_are_hand_derived(clean: Facts) -> None:
    assert clean.aging == (
        ("-1", "NOT_DUE"),
        ("0", "0_30"),
        ("30", "0_30"),
        ("31", "31_60"),
        ("91", "91_PLUS"),
    )


def test_feature_labels_are_the_three_known_labels(clean: Facts) -> None:
    assert {f.label for f in clean.features} <= set(report.LABELS)
    assert {f.label for f in clean.features} == set(report.LABELS)
    names = [f.name for f in clean.features]
    assert len(names) == len(set(names)) == 11
    without = run_local.features(1, 2, False)
    snow = next(f for f in without if f.name == "Snowpark handlers")
    assert snow.label == report.NOT_RUN


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0, "0.00"),
        (5, "0.05"),
        (-5, "-0.05"),
        (100, "1.00"),
        (123_456, "1,234.56"),
        (-99_999_999, "-999,999.99"),
        (10**15, "10,000,000,000,000.00"),
    ],
)
def test_cents_formatting(value: int, text: str) -> None:
    assert report.cents(value) == text


def test_rendered_page_is_complete_and_self_contained(clean: Facts) -> None:
    text = report.render(clean)
    parser = parsed(text)
    assert text.startswith("<!doctype html>")
    assert '<html lang="en">' in text
    assert 'name="viewport"' in text
    assert "<title>ledgersnow local run report</title>" in text
    assert report.NOTICE in text
    assert report.DISCLAIMER in text
    assert text.count("Synthetic data only") >= 2
    assert "Nothing here ran on Snowflake." in text
    for forbidden in (
        "<script",
        "<link",
        "@import",
        "url(",
        "src=",
        "href=",
        "http://",
    ):
        assert forbidden not in text, forbidden
    assert parser.tags.count("table") == 4
    assert parser.tags.count("caption") == 4
    assert text.count('tabindex="0"') == 4
    assert text.count("<th scope=") == text.count("<th ")
    assert "(not balanced)" not in text


def test_planted_page_marks_the_difference(planted: Facts) -> None:
    text = report.render(planted)
    parsed(text)
    assert text.count("(not balanced)") == 1
    assert "123.45 (not balanced)" in text
    assert "planted unbalanced entry" in text


def test_every_row_has_a_text_label_not_only_a_colour(clean: Facts) -> None:
    text = report.render(clean)
    for label in report.LABELS:
        assert f"{report.SYMBOLS[label]} {label}" in text


def test_text_is_escaped() -> None:
    facts = Facts(
        True,
        (),
        0,
        0,
        0,
        (PeriodRow("<b>", 1, 5, 5),),
        (RoleRow("<i>", 1, 1, ("<script>",)),),
        (("<x>", "&"),),
        "<img src=x>",
        (Feature("<u>", report.RAN, "a & b"),),
    )
    text = report.render(facts)
    parsed(text)
    for raw in ("<b>", "<i>", "<script>", "<img", "<u>", "<x>"):
        assert raw not in text
    assert "&lt;script&gt;" in text and "a &amp; b" in text


def test_empty_facts_render_empty_tables() -> None:
    facts = Facts(False, (), 0, 0, 0, (), (), (), None, ())
    text = report.render(facts)
    parsed(text)
    assert text.count("<tbody></tbody>") == 4
    assert "not run: the Snowpark local testing extra is missing" in text
    assert "A second COPY loaded 0 files." in text


def test_write_report_creates_and_refuses_to_overwrite(tmp_path: Path) -> None:
    target = run_local.write_report(tmp_path / "out", "first")
    assert target == tmp_path / "out" / "report.html"
    assert target.read_text(encoding="utf-8") == "first"
    with pytest.raises(
        run_local.DemoError, match="report.html already exists, nothing was changed"
    ):
        run_local.write_report(tmp_path / "out", "second")
    assert target.read_text(encoding="utf-8") == "first"


def test_failed_write_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.fdopen

    def broken(fd: int, mode: str, encoding: str) -> object:
        handle = real(fd, mode, encoding=encoding)
        handle.close()
        raise OSError("disk full")

    monkeypatch.setattr(os, "fdopen", broken)
    with pytest.raises(OSError, match="disk full"):
        run_local.write_report(tmp_path / "out", "x")
    assert list((tmp_path / "out").iterdir()) == []


def test_write_report_refuses_links_and_files(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(
        run_local.DemoError, match="output folder is not a plain folder"
    ):
        run_local.write_report(link, "x")
    assert list(real.iterdir()) == []
    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    with pytest.raises(run_local.DemoError, match="cannot use output folder"):
        run_local.write_report(plain, "x")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "report.html").symlink_to(tmp_path / "elsewhere.txt")
    with pytest.raises(run_local.DemoError, match="report.html already exists"):
        run_local.write_report(folder, "x")
    assert not (tmp_path / "elsewhere.txt").exists()


@pytest.mark.slow
def test_command_line_runs_twice_and_refuses_the_second_time(tmp_path: Path) -> None:
    out = tmp_path / "o"
    command = [sys.executable, str(DEMO / "run_local.py"), "--out", str(out)]
    first = subprocess.run(command, capture_output=True, text=True, check=False)
    assert first.returncode == 0, first.stderr
    assert first.stdout == f"report written to {out / 'report.html'}\n"
    page = (out / "report.html").read_text(encoding="utf-8")
    assert "planted" not in page
    second = subprocess.run(command, capture_output=True, text=True, check=False)
    assert second.returncode == 1
    assert second.stderr == "error: report.html already exists, nothing was changed\n"
    planted = tmp_path / "p"
    run = subprocess.run(
        [*command[:2], "--out", str(planted), "--planted"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "123.45 (not balanced)" in (planted / "report.html").read_text("utf-8")
