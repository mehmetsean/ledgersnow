from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.sqlcheck import (
    Seg,
    _read_token,
    _starts_token,
    check_text,
    normalize,
    scan,
    split_statements,
)

SAFE = "abcdefghij XYZ_0123456789,()="
safe_text = st.text(alphabet=SAFE, min_size=1, max_size=20).filter(
    lambda s: s.strip() != ""
)


def test_two_statements() -> None:
    assert split_statements("SELECT 1; SELECT 2;") == ["SELECT 1", "SELECT 2"]


def test_last_statement_without_semicolon() -> None:
    assert split_statements("SELECT 1;\nSELECT 2") == ["SELECT 1", "SELECT 2"]


def test_empty_and_blank_text() -> None:
    assert split_statements("") == []
    assert split_statements(" \n ;; ; ") == []


def test_comment_only_chunk_is_dropped() -> None:
    assert split_statements("-- nothing\n; /* x */ ; SELECT 1") == ["SELECT 1"]


def test_semicolon_in_single_quotes() -> None:
    assert split_statements("SELECT 'a;b'; SELECT 2") == ["SELECT 'a;b'", "SELECT 2"]


def test_doubled_quote_stays_inside_string() -> None:
    text = "SELECT 'it''s;ok'; SELECT 2"
    assert split_statements(text) == ["SELECT 'it''s;ok'", "SELECT 2"]


def test_backslash_quote_stays_inside_string() -> None:
    text = r"SELECT 'it\'s;ok'; SELECT 2"
    assert split_statements(text) == [r"SELECT 'it\'s;ok'", "SELECT 2"]


def test_semicolon_in_double_quotes() -> None:
    assert split_statements('SELECT "a;b" FROM t; SELECT 2') == [
        'SELECT "a;b" FROM t',
        "SELECT 2",
    ]


def test_dollar_body_keeps_semicolons() -> None:
    body = "CREATE PROCEDURE p() AS $$\nx = 1;\ny = 'a;b';\n$$"
    assert split_statements(body + "; SELECT 2") == [body, "SELECT 2"]


def test_semicolon_in_comments() -> None:
    text = "SELECT 1 -- a;b\n; SELECT 2 // c;d\n; SELECT 3 /* e;f */"
    assert split_statements(text) == [
        "SELECT 1 -- a;b",
        "SELECT 2 // c;d",
        "SELECT 3 /* e;f */",
    ]


def test_comment_markers_inside_strings_are_text() -> None:
    assert split_statements("SELECT '-- x'; SELECT '/* y'") == [
        "SELECT '-- x'",
        "SELECT '/* y'",
    ]


def test_unterminated_forms_are_reported() -> None:
    cases = [
        ("SELECT 'abc", "string"),
        ('SELECT "abc', "ident"),
        ("SELECT $$abc", "dollar"),
        ("SELECT /* abc", "comment"),
    ]
    for text, kind in cases:
        assert scan(text)[1] == kind
        findings = check_text(text)
        assert findings[-1].kind == "FILE"
        assert findings[-1].message == f"unterminated {kind}"


def test_closed_text_has_no_open_kind() -> None:
    assert scan("SELECT 'a' -- end")[1] is None


def test_normalize() -> None:
    text = "create  table\n x /* c */ (a int) -- tail\n"
    assert normalize(text) == "CREATE TABLE X (A INT)"


@given(st.text())
def test_split_never_raises(text: str) -> None:
    result = split_statements(text)
    assert all(s == s.strip() and s != "" for s in result)


@given(st.text())
def test_check_text_never_raises(text: str) -> None:
    check_text(text)


@given(st.lists(safe_text, max_size=6))
def test_split_matches_plain_join(parts: list[str]) -> None:
    text = ";".join(parts)
    assert split_statements(text) == [p.strip() for p in parts if p.strip()]


@given(safe_text, safe_text)
def test_quoted_semicolon_never_splits(a: str, b: str) -> None:
    statement = f"SELECT '{a};{b}'"
    assert split_statements(statement + ";" + statement) == [statement, statement]


@given(safe_text, safe_text)
def test_dollar_body_never_splits(a: str, b: str) -> None:
    statement = f"X $${a};{b}$$"
    assert split_statements(statement) == [statement]


def test_dollars_inside_a_word_are_not_a_quote() -> None:
    assert split_statements("SELECT a$$b FROM t;") == ["SELECT a$$b FROM t"]
    assert split_statements("SELECT a$$b FROM t; SELECT 2;") == [
        "SELECT a$$b FROM t",
        "SELECT 2",
    ]
    assert scan("SELECT a$$b FROM t;")[1] is None


def test_dollars_at_a_token_start_still_quote() -> None:
    assert split_statements("SELECT $$a;b$$; SELECT 2") == [
        "SELECT $$a;b$$",
        "SELECT 2",
    ]
    assert split_statements("X=$$a;b$$") == ["X=$$a;b$$"]
    assert split_statements("$$a;b$$") == ["$$a;b$$"]


def test_check_text_accepts_dollars_inside_a_word() -> None:
    assert check_text("SELECT a$$b FROM t;") == []


def slow_scan(text: str) -> tuple[list[list[Seg]], str | None]:
    statements: list[list[Seg]] = []
    current: list[Seg] = []
    code = ""
    open_kind = None
    i = 0
    while i < len(text):
        if text[i] == ";":
            if code:
                current.append(("code", code))
                code = ""
            statements.append(current)
            current = []
            i += 1
        elif _starts_token(text, i):
            if code:
                current.append(("code", code))
                code = ""
            kind, end, closed = _read_token(text, i)
            current.append((kind, text[i:end]))
            if not closed:
                open_kind = kind
            i = end
        else:
            code += text[i]
            i += 1
    if code:
        current.append(("code", code))
    statements.append(current)
    return statements, open_kind


@given(st.text(alphabet="ab $;'\"/*-\n\\_"))
def test_scan_matches_a_char_by_char_scan(text: str) -> None:
    assert scan(text) == slow_scan(text)


def test_scan_keeps_long_plain_text_whole() -> None:
    assert scan("SELECT 1 FROM t") == ([[("code", "SELECT 1 FROM t")]], None)
