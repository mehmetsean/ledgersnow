import re
import string
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.release import (
    KEYWORDS,
    RESERVED,
    ReleaseError,
    release_statements,
    swap_statements,
)
from ledgersnow.sqlcheck import check_text, kind_of, split_statements

GOOD_NAME = st.from_regex(r"[A-Z_][A-Z0-9_]{0,59}", fullmatch=True).filter(
    lambda n: n not in KEYWORDS
)
LETTERS = string.ascii_uppercase + "_"
DIGITS = string.digits
READ_KINDS = ("SELECT", "USE")


def pair() -> st.SearchStrategy[tuple[str, str]]:
    return st.tuples(GOOD_NAME, GOOD_NAME).filter(lambda p: p[0] != p[1])


def test_release_with_offset_hand_written() -> None:
    assert release_statements("DB", at_offset_seconds=60, clone_name="DB_NEW") == [
        "CREATE DATABASE DB_NEW CLONE DB AT (OFFSET => -60)",
        "USE SCHEMA DB_NEW.INFORMATION_SCHEMA",
        "SELECT * FROM TABLE(POLICY_REFERENCES("
        "REF_ENTITY_NAME => 'DB_NEW.CORE.JOURNAL_LINES', "
        "REF_ENTITY_DOMAIN => 'TABLE'))",
    ]


def test_release_without_offset_has_no_time_travel() -> None:
    out = release_statements("DB", at_offset_seconds=None, clone_name="C")
    assert out[0] == "CREATE DATABASE C CLONE DB"
    assert not any("OFFSET" in s for s in out)


def test_swap_hand_written() -> None:
    assert swap_statements("A", "B") == ["ALTER DATABASE A SWAP WITH B"]


@pytest.mark.parametrize("offset", [1, 86400])
def test_offset_edges_are_accepted(offset: int) -> None:
    out = release_statements("DB", at_offset_seconds=offset, clone_name="C")
    assert out[0].endswith(f"AT (OFFSET => -{offset})")


@pytest.mark.parametrize("offset", [0, -5, 86401, True, False, 1.0, "60", b"60"])
def test_bad_offsets_are_refused(offset: Any) -> None:
    with pytest.raises(ReleaseError, match="offset must be"):
        release_statements("DB", at_offset_seconds=offset, clone_name="C")


BAD_NAMES = [
    "",
    "a",
    "db",
    "1DB",
    "A" * 61,
    "A B",
    "A;DROP",
    "A-B",
    "A.B",
    'A"B',
    "A\n",
    "ÄB",
    "ＡＢ",
    "A١",
    None,
    5,
    b"AB",
]


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_bad_clone_names_are_refused(bad: Any) -> None:
    with pytest.raises(ReleaseError, match=re.escape("clone name must match")):
        release_statements("DB", at_offset_seconds=None, clone_name=bad)


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_bad_database_names_are_refused(bad: Any) -> None:
    with pytest.raises(ReleaseError, match=re.escape("database name must match")):
        release_statements(bad, at_offset_seconds=None, clone_name="C")


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_bad_swap_names_are_refused(bad: Any) -> None:
    with pytest.raises(ReleaseError, match="database name must match"):
        swap_statements(bad, "B")
    with pytest.raises(ReleaseError, match="database name must match"):
        swap_statements("A", bad)


def test_longest_name_is_accepted() -> None:
    name = "A" + "9" * 59
    out = release_statements("DB", at_offset_seconds=None, clone_name=name)
    assert out[0] == f"CREATE DATABASE {name} CLONE DB"


def test_same_names_are_refused() -> None:
    with pytest.raises(ReleaseError, match="must differ"):
        release_statements("DB", at_offset_seconds=None, clone_name="DB")
    with pytest.raises(ReleaseError, match="two different"):
        swap_statements("A", "A")


def test_error_message_shows_the_value_safely() -> None:
    with pytest.raises(ReleaseError, match=re.escape("got 'A\\n;DROP'")):
        release_statements("DB", at_offset_seconds=None, clone_name="A\n;DROP")


@given(pair(), st.one_of(st.none(), st.integers(1, 86400)))
def test_any_valid_input_gives_clean_one_line_statements(
    names: tuple[str, str], offset: int | None
) -> None:
    db, clone = names
    out = release_statements(db, at_offset_seconds=offset, clone_name=clone)
    text = ";\n".join(out)
    assert check_text(text) == []
    assert split_statements(text) == out
    for statement in out:
        assert "\n" not in statement and ";" not in statement


@given(pair(), st.integers(1, 86400))
def test_time_travel_only_in_a_clone_never_in_a_write(
    names: tuple[str, str], offset: int
) -> None:
    out = release_statements(names[0], at_offset_seconds=offset, clone_name=names[1])
    marked = [s for s in out if "OFFSET" in s]
    assert len(marked) == 1
    assert marked[0].startswith("CREATE DATABASE ")
    assert f" CLONE {names[0]} AT (OFFSET => -{offset})" in marked[0]
    for statement in out:
        if kind_of(statement) not in ("CREATE DATABASE",):
            assert kind_of(statement) in READ_KINDS
            assert "OFFSET" not in statement


@given(pair())
def test_swap_statements_are_clean(names: tuple[str, str]) -> None:
    out = swap_statements(*names)
    assert out == [f"ALTER DATABASE {names[0]} SWAP WITH {names[1]}"]
    assert check_text(out[0]) == []


@given(st.text(max_size=80))
def test_any_text_name_is_refused_or_gives_clean_statements(name: str) -> None:
    try:
        out = release_statements("DB", at_offset_seconds=None, clone_name=name)
    except ReleaseError:
        return
    assert check_text(";\n".join(out)) == []
    assert out[0] == f"CREATE DATABASE {name} CLONE DB"
    assert len(split_statements(";".join(out))) == len(out)


@given(st.one_of(st.integers(), st.floats(), st.text(max_size=5), st.none()))
def test_any_offset_is_refused_or_in_range(offset: Any) -> None:
    try:
        out = release_statements("DB", at_offset_seconds=offset, clone_name="C")
    except ReleaseError:
        assert not (type(offset) is int and 1 <= offset <= 86400)
        return
    assert offset is None or (type(offset) is int and 1 <= offset <= 86400)
    assert ("OFFSET" in out[0]) == (offset is not None)


@pytest.mark.parametrize("word", ["GRANT", "SELECT", "TABLE", "FROM"])
def test_sql_keywords_are_refused_as_names(word: str) -> None:
    with pytest.raises(ReleaseError, match="is a SQL keyword"):
        release_statements("DB", at_offset_seconds=None, clone_name=word)
    with pytest.raises(ReleaseError, match="is a SQL keyword"):
        swap_statements("A", word)


NAMED = [
    "ACCOUNT",
    "CONNECT",
    "CONNECTION",
    "FOLLOWING",
    "GSCLUSTER",
    "INCREMENT",
    "ISSUE",
    "ORGANIZATION",
    "TRY_CAST",
    "WHENEVER",
]


@pytest.mark.parametrize("word", NAMED)
def test_documented_reserved_words_are_refused(word: str) -> None:
    with pytest.raises(ReleaseError, match="is a SQL keyword"):
        release_statements("DB", at_offset_seconds=None, clone_name=word)
    with pytest.raises(ReleaseError, match="is a SQL keyword"):
        release_statements(word, at_offset_seconds=None, clone_name="C")


def test_reserved_list_has_the_documented_size() -> None:
    assert len(RESERVED) == 92
    assert set(NAMED) <= RESERVED
    assert all(len(w) > 1 and w == w.upper() for w in RESERVED)
