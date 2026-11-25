import re
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.proof.names import (
    ALL_DEV,
    DEV_ROLES,
    TOKEN_RE,
    NamesError,
    make_names,
    mapping,
    new_token,
    rename,
)
from ledgersnow.release import NAME_RE

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "0A1B2C3D"
SQL_FILES = sorted((ROOT / "sql").rglob("*.sql"))


def test_names_for_a_fixed_token() -> None:
    names = make_names(TOKEN)
    assert names.database == "LEDGERSNOW_PROOF_0A1B2C3D"
    assert names.clone == "LEDGERSNOW_PROOF_0A1B2C3D_CLONE"
    assert names.clone_past == "LEDGERSNOW_PROOF_0A1B2C3D_PAST"
    assert names.warehouse == "LEDGERSNOW_PROOF_0A1B2C3D_WH"
    assert names.monitor == "LEDGERSNOW_PROOF_0A1B2C3D_MON"
    assert names.run_role == "LEDGERSNOW_PROOF_0A1B2C3D_RUN"
    assert names.role("LEDGER_WH_USE") == "LEDGERSNOW_PROOF_0A1B2C3D_WH_USE"
    assert names.role("LEDGER_ANALYST") == "LEDGERSNOW_PROOF_0A1B2C3D_ANALYST"


def test_every_name_is_unique_and_valid() -> None:
    names = make_names(TOKEN)
    every = names.every_name()
    assert len(every) == len(set(every)) == 4 + 2 + len(DEV_ROLES)
    for name in every:
        assert NAME_RE.fullmatch(name)
        assert name.startswith("LEDGERSNOW_PROOF_0A1B2C3D")


def test_unknown_role_is_refused() -> None:
    with pytest.raises(NamesError, match=re.escape("unknown role name: 'SYSADMIN'")):
        make_names(TOKEN).role("SYSADMIN")


@pytest.mark.parametrize(
    "token", ["", "0a1b2c3d", "0A1B2C3", "0A1B2C3D0", "0A1B2C3G", "0A1B2C3D\n"]
)
def test_bad_token_is_refused(token: str) -> None:
    with pytest.raises(
        NamesError, match=re.escape("token must be 8 upper case hex digits")
    ):
        make_names(token)


def test_non_text_token_is_refused() -> None:
    bad: Any = 12345678
    with pytest.raises(
        NamesError, match=re.escape("token must be 8 upper case hex digits")
    ):
        make_names(bad)


def test_new_token_shape_and_spread() -> None:
    tokens = {new_token() for _ in range(50)}
    assert len(tokens) > 40
    for token in tokens:
        assert TOKEN_RE.fullmatch(token)


@given(st.text(max_size=20))
def test_make_names_only_raises_names_error(token: str) -> None:
    try:
        names = make_names(token)
    except NamesError:
        assert TOKEN_RE.fullmatch(token) is None
    else:
        assert names.token == token


@given(st.from_regex(r"[0-9A-F]{8}", fullmatch=True))
def test_any_valid_token_gives_valid_names(token: str) -> None:
    for name in make_names(token).every_name():
        assert NAME_RE.fullmatch(name)


def test_rename_hand_written_cases() -> None:
    names = make_names(TOKEN)
    text = (
        "USE LEDGERSNOW_DEV; ALTER WAREHOUSE LEDGER_WH SET X = 1; "
        "GRANT USAGE ON WAREHOUSE LEDGER_WH TO ROLE LEDGER_WH_USE; "
        "IS_ROLE_IN_SESSION('LEDGER_ANALYST') ledger_wh"
    )
    want = (
        "USE LEDGERSNOW_PROOF_0A1B2C3D; "
        "ALTER WAREHOUSE LEDGERSNOW_PROOF_0A1B2C3D_WH SET X = 1; "
        "GRANT USAGE ON WAREHOUSE LEDGERSNOW_PROOF_0A1B2C3D_WH "
        "TO ROLE LEDGERSNOW_PROOF_0A1B2C3D_WH_USE; "
        "IS_ROLE_IN_SESSION('LEDGERSNOW_PROOF_0A1B2C3D_ANALYST') "
        "LEDGERSNOW_PROOF_0A1B2C3D_WH"
    )
    assert rename(text, names) == want


def test_rename_leaves_longer_words_alone() -> None:
    names = make_names(TOKEN)
    for word in ["LEDGER_WH2", "XLEDGER_WH", "LEDGER_WHX", "MY_LEDGERSNOW_DEV"]:
        assert rename(word, names) == word


def test_rename_leaves_words_that_touch_a_dollar_sign() -> None:
    names = make_names(TOKEN)
    for word in ["LEDGER_WH$X", "$LEDGER_WH", "A$LEDGER_WH", "LEDGER_WH$"]:
        assert rename(word, names) == word
    one = "LEDGERSNOW_PROOF_0A1B2C3D_WH"
    assert rename("a LEDGER_WH$ b LEDGER_WH", names) == f"a LEDGER_WH$ b {one}"
    assert rename("(LEDGER_WH)", names) == f"({one})"


def test_rename_does_not_rescan_a_replacement() -> None:
    names = make_names(TOKEN)
    once = rename("LEDGER_WH", names)
    assert rename(once, names) == once


def test_mapping_covers_every_dev_name() -> None:
    assert set(mapping(make_names(TOKEN))) == set(ALL_DEV)


def test_shipped_sql_files_are_found() -> None:
    assert len(SQL_FILES) >= 20


def test_rename_removes_every_dev_name_from_shipped_sql() -> None:
    names = make_names(TOKEN)
    dev = {word.upper() for word in ALL_DEV}
    before = 0
    for path in SQL_FILES:
        text = path.read_text(encoding="utf-8")
        words_before = [w.upper() for w in re.findall(r"[A-Za-z0-9_$]+", text)]
        before += sum(1 for w in words_before if w in dev)
        words_after = [
            w.upper() for w in re.findall(r"[A-Za-z0-9_$]+", rename(text, names))
        ]
        assert not dev & set(words_after), path.name
    assert before > 30
