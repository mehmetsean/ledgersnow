import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.credits import (
    DEFAULT_PATH,
    CreditsError,
    canonical_size,
    load_rates,
    warehouse_credits,
)

RATES = {"XSMALL": 1, "SMALL": 2, "XLARGE": 16, "X5LARGE": 256}


def test_shipped_file_has_the_documented_doubling() -> None:
    rates, minimum = load_rates()
    assert minimum == 60
    assert list(rates.values()) == [1, 2, 4, 8, 16, 32, 64, 128, 256, 512]
    assert list(rates)[:3] == ["XSMALL", "SMALL", "MEDIUM"]


def test_shipped_file_names_url_and_date() -> None:
    text = DEFAULT_PATH.read_text(encoding="utf-8")
    assert (
        'url = "https://docs.snowflake.com/en/user-guide/warehouses-overview"' in text
    )
    assert 'read = "2026-11-25"' in text


def test_hand_derived_values() -> None:
    assert warehouse_credits("XSMALL", 3600, RATES, 60) == 1.0
    assert warehouse_credits("SMALL", 1800, RATES, 60) == 1.0
    assert warehouse_credits("XSMALL", 90, RATES, 60) == 0.025
    assert warehouse_credits("XLARGE", 7200, RATES, 60) == 32.0


def test_zero_seconds_is_zero_credits() -> None:
    assert warehouse_credits("XSMALL", 0, RATES, 60) == 0.0


@pytest.mark.parametrize(
    "size, seconds, shown",
    [
        ("XSMALL", 60, 0.017),
        ("XSMALL", 61, 0.017),
        ("XSMALL", 120, 0.033),
        ("XSMALL", 600, 0.167),
        ("XSMALL", 3600, 1.0),
        ("XLARGE", 60, 0.267),
        ("XLARGE", 61, 0.271),
        ("XLARGE", 600, 2.667),
        ("X5LARGE", 3600, 256.0),
    ],
)
def test_matches_the_billing_table_in_the_docs(
    size: str, seconds: int, shown: float
) -> None:
    rates, minimum = load_rates()
    got = warehouse_credits(size, seconds, rates, minimum)
    assert got == pytest.approx(shown, abs=0.0005)


def test_short_run_is_billed_the_minimum() -> None:
    assert warehouse_credits("XSMALL", 1, RATES, 60) == warehouse_credits(
        "XSMALL", 60, RATES, 60
    )


def test_bad_inputs_are_refused() -> None:
    with pytest.raises(CreditsError, match="unknown warehouse size"):
        warehouse_credits("HUGE", 60, RATES, 60)
    for bad in (-1, True, 1.5, "60"):
        with pytest.raises(CreditsError, match="seconds must be"):
            warehouse_credits("XSMALL", bad, RATES, 60)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("missing.toml", None, "cannot read missing.toml: No such file or directory"),
        (
            "broken.toml",
            "[credits_per_hour",
            "broken.toml is not valid TOML: Expected ']' at the end of a table "
            "declaration (at end of document)",
        ),
        ("latin.toml", b"\xff", "latin.toml is not valid UTF-8"),
        (
            "norates.toml",
            "[source]\nmin_billed_seconds = 60\n",
            "credits.toml has no credits_per_hour table",
        ),
        (
            "nosource.toml",
            "[credits_per_hour]\nXSMALL = 1\n",
            "credits.toml has no source table",
        ),
        (
            "zero.toml",
            "[source]\nmin_billed_seconds = 60\n[credits_per_hour]\nXSMALL = 0\n",
            "rate XSMALL must be a positive whole number",
        ),
        (
            "float.toml",
            "[source]\nmin_billed_seconds = 60\n[credits_per_hour]\nXSMALL = 1.5\n",
            "rate XSMALL must be a positive whole number",
        ),
        (
            "nomin.toml",
            "[source]\n[credits_per_hour]\nXSMALL = 1\n",
            "min_billed_seconds must be a positive whole number",
        ),
    ],
)
def test_bad_files_are_refused(
    tmp_path: Path, name: str, text: str | bytes | None, message: str
) -> None:
    path = tmp_path / name
    if isinstance(text, str):
        path.write_text(text, encoding="utf-8")
    elif isinstance(text, bytes):
        path.write_bytes(text)
    with pytest.raises(CreditsError, match=re.escape(message) + "$"):
        load_rates(path)


@given(st.integers(60, 10**7), st.integers(0, 10**6))
def test_credits_are_linear_above_the_minimum(seconds: int, extra: int) -> None:
    a = warehouse_credits("SMALL", seconds, RATES, 60)
    b = warehouse_credits("SMALL", seconds + extra, RATES, 60)
    assert b - a == pytest.approx(2 * extra / 3600, abs=1e-6)
    assert warehouse_credits("XSMALL", seconds, RATES, 60) * 2 == pytest.approx(a)


@given(st.integers(0, 10**7))
def test_credits_never_decrease(seconds: int) -> None:
    now = warehouse_credits("XSMALL", seconds, RATES, 60)
    later = warehouse_credits("XSMALL", seconds + 1, RATES, 60)
    assert 0 <= now <= later


@pytest.mark.parametrize(
    "text, size",
    [
        ("XSMALL", "XSMALL"),
        ("'xsmall'", "XSMALL"),
        ("'X-Small'", "XSMALL"),
        ("'2X-Large'", "XXLARGE"),
        ("X2LARGE", "XXLARGE"),
        ("'6X-LARGE'", "X6LARGE"),
        ("'x-large'", "XLARGE"),
    ],
)
def test_size_synonyms_map_to_a_stored_size(text: str, size: str) -> None:
    assert canonical_size(text) == size
    assert size in load_rates()[0]
