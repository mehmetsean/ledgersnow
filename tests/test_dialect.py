import re

import duckdb
import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgersnow.dialect import SKIPPED, DialectError, to_duckdb

SKIPPED_SAMPLES = [
    ("CREATE STAGE", "CREATE STAGE IF NOT EXISTS RAW.st"),
    ("CREATE FILE FORMAT", "CREATE FILE FORMAT RAW.ff TYPE = CSV"),
    ("CREATE PIPE", "CREATE PIPE RAW.p AS COPY INTO RAW.t FROM @RAW.st"),
    ("CREATE STREAM", "CREATE STREAM RAW.s ON TABLE RAW.t"),
    ("CREATE TASK", "CREATE TASK META.t AFTER META.r AS CALL META.p()"),
    ("ALTER TASK", "ALTER TASK META.t RESUME"),
    ("CREATE DYNAMIC TABLE", "CREATE DYNAMIC TABLE MART.d TARGET_LAG = '1 minute'"),
    ("CREATE MASKING POLICY", "CREATE MASKING POLICY SECURITY.m AS (v VARCHAR)"),
    ("CREATE ROW ACCESS POLICY", "CREATE ROW ACCESS POLICY SECURITY.r AS (s VARCHAR)"),
    ("ALTER TABLE POLICY", "ALTER TABLE CORE.t ADD ROW ACCESS POLICY S.r ON (a)"),
    ("CREATE RESOURCE MONITOR", "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5"),
    ("CREATE WAREHOUSE", "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL"),
    ("CREATE ROLE", "CREATE ROLE loader"),
    ("GRANT", "GRANT USAGE ON SCHEMA RAW TO ROLE loader"),
    ("REVOKE", "REVOKE USAGE ON SCHEMA RAW FROM ROLE loader"),
    ("CREATE PROCEDURE", "CREATE PROCEDURE META.p() RETURNS VARCHAR"),
    ("CREATE FUNCTION", "CREATE FUNCTION META.f() RETURNS VARCHAR"),
    ("USE", "USE ROLE SYSADMIN"),
    ("UNDROP", "UNDROP TABLE CORE.t"),
]


def test_samples_cover_every_skipped_kind() -> None:
    assert {kind for kind, _ in SKIPPED_SAMPLES} == set(SKIPPED)


@pytest.mark.parametrize("kind, statement", SKIPPED_SAMPLES)
def test_skipped_statement_returns_none(kind: str, statement: str) -> None:
    assert to_duckdb(statement) is None


def test_every_skip_has_a_reason() -> None:
    assert all(reason.strip() for reason in SKIPPED.values())


@pytest.mark.parametrize(
    "source, expected",
    [
        ("a NUMBER(18,0)", "a BIGINT"),
        ("a number(18, 0)", "a BIGINT"),
        ("a NUMBER(1,0)", "a BIGINT"),
        ("a NUMBER(19,0)", "a DECIMAL(19,0)"),
        ("a NUMBER(38,0)", "a DECIMAL(38,0)"),
        ("a NUMBER(10,2)", "a DECIMAL(10,2)"),
    ],
)
def test_rewrite_number(source: str, expected: str) -> None:
    assert to_duckdb(f"CREATE TABLE t ({source})") == f"CREATE TABLE t ({expected})"


@pytest.mark.parametrize(
    "source", ["TIMESTAMP_NTZ", "timestamp_ntz(9)", "TIMESTAMP_NTZ ( 3 )"]
)
def test_rewrite_timestamp_ntz(source: str) -> None:
    assert to_duckdb(f"CREATE TABLE t (a {source})") == "CREATE TABLE t (a TIMESTAMP)"


def test_rewrite_primary_key_is_dropped() -> None:
    assert (
        to_duckdb("CREATE TABLE t (a VARCHAR, PRIMARY KEY (a))")
        == "CREATE TABLE t (a VARCHAR)"
    )
    assert (
        to_duckdb(
            "CREATE TABLE t (a VARCHAR, b DATE, CONSTRAINT pk PRIMARY KEY (a, b))"
        )
        == "CREATE TABLE t (a VARCHAR, b DATE)"
    )


def test_rewrite_cluster_by_is_dropped() -> None:
    assert (
        to_duckdb("CREATE TABLE t (a VARCHAR, b DATE) CLUSTER BY (b, a)")
        == "CREATE TABLE t (a VARCHAR, b DATE)"
    )


def test_text_inside_strings_and_comments_is_kept() -> None:
    statement = "SELECT 'NUMBER(18,0), PRIMARY KEY (a)' -- TIMESTAMP_NTZ"
    assert to_duckdb(statement) == statement


def test_plain_statement_passes_through() -> None:
    assert to_duckdb("  SELECT 1 AS a  ") == "SELECT 1 AS a"
    assert to_duckdb("CREATE SCHEMA IF NOT EXISTS RAW") == (
        "CREATE SCHEMA IF NOT EXISTS RAW"
    )


def test_semicolons_are_kept_when_text_holds_two_statements() -> None:
    assert to_duckdb("SELECT 1; SELECT 2") == "SELECT 1; SELECT 2"


def test_primary_key_is_not_enforced_after_rewrite() -> None:
    conn = duckdb.connect()
    statement = to_duckdb("CREATE TABLE t (a VARCHAR, n NUMBER(18,0), PRIMARY KEY (a))")
    assert statement is not None
    conn.execute(statement)
    conn.execute("INSERT INTO t VALUES ('x', 9000000000000000000)")
    conn.execute("INSERT INTO t VALUES ('x', 1)")
    rows = conn.execute("SELECT count(*), sum(n::HUGEINT) FROM t").fetchone()
    assert rows == (2, 9000000000000000001)


@given(st.text(alphabet="xyz01 ,_", max_size=40))
def test_statement_without_keywords_is_unchanged(body: str) -> None:
    statement = "SELECT " + body
    assert to_duckdb(statement) == statement.strip()


@given(
    st.lists(
        st.sampled_from(
            [
                "NUMBER(10,0)",
                "NUMBER(10,2)",
                "TIMESTAMP_NTZ(9)",
                ", PRIMARY KEY (a)",
                "CLUSTER BY (a)",
                "x",
            ]
        ),
        max_size=6,
    )
)
def test_quoted_text_is_never_changed(parts: list[str]) -> None:
    quoted = "'" + " ".join(parts) + "'"
    assert to_duckdb("SELECT " + quoted) == "SELECT " + quoted


def test_rewrite_variant_and_parse_json() -> None:
    assert to_duckdb("CREATE TABLE t (d VARIANT, e variant)") == (
        "CREATE TABLE t (d JSON, e JSON)"
    )
    assert to_duckdb("SELECT PARSE_JSON(?), parse_json ( x )") == (
        "SELECT json(?), json( x )"
    )


def test_rewrite_flatten() -> None:
    source = "SELECT 1 FROM t j, LATERAL FLATTEN(INPUT => j.doc) f"
    assert to_duckdb(source) == (
        "SELECT 1 FROM t j, LATERAL (SELECT UNNEST(CAST(j.doc AS JSON[])) AS value) f"
    )
    spaced = "FROM t j, lateral flatten ( input => j.doc ) AS f"
    assert to_duckdb(spaced) == (
        "FROM t j, LATERAL (SELECT UNNEST(CAST(j.doc AS JSON[])) AS value) f"
    )


def test_rewrite_path() -> None:
    assert to_duckdb("SELECT f.value:account_id::VARCHAR") == (
        "SELECT CAST(json_extract_string(f.value, '$.account_id') AS VARCHAR)"
    )
    assert to_duckdb("SELECT d:a::NUMBER(18,0)") == (
        "SELECT CAST(json_extract_string(d, '$.a') AS BIGINT)"
    )
    assert to_duckdb("SELECT d:a::NUMBER(10, 2)") == (
        "SELECT CAST(json_extract_string(d, '$.a') AS DECIMAL(10,2))"
    )
    assert to_duckdb("SELECT d:a") == "SELECT json_extract(d, '$.a')"


def test_plain_casts_and_strings_are_not_paths() -> None:
    assert to_duckdb("SELECT a::VARCHAR, b.c::DATE") == "SELECT a::VARCHAR, b.c::DATE"
    text = "SELECT 'x:y', '{\"a\": 1}' -- d:a"
    assert to_duckdb(text) == text


def test_json_rewrites_run_on_duckdb() -> None:
    conn = duckdb.connect()
    for sql in [
        "CREATE TABLE t (doc VARIANT)",
        'INSERT INTO t SELECT PARSE_JSON(\'[{"k": "a", "n": "7"}, {"k": "b"}]\')',
    ]:
        run = to_duckdb(sql)
        assert run is not None
        conn.execute(run)
    query = to_duckdb(
        "SELECT f.value:k::VARCHAR, f.value:n::NUMBER(5,0) FROM t, "
        "LATERAL FLATTEN(INPUT => t.doc) f ORDER BY 1"
    )
    assert query is not None
    assert conn.execute(query).fetchall() == [("a", 7), ("b", None)]


@given(st.text(alphabet="xyz01 ,_:.", max_size=40))
def test_json_rules_never_raise(body: str) -> None:
    try:
        out = to_duckdb("SELECT " + body)
    except DialectError:
        return
    assert out is not None


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("SELECT v:a.b", "nested or indexed VARIANT path is not supported"),
        ("SELECT t.v:a.b::VARCHAR", "nested or indexed VARIANT path is not supported"),
        ("SELECT v:a[0]", "nested or indexed VARIANT path is not supported"),
        ("SELECT v:a [0]", "nested or indexed VARIANT path is not supported"),
        ("SELECT v:a:b", "nested or indexed VARIANT path is not supported"),
        ("SELECT v:a :b", "nested or indexed VARIANT path is not supported"),
        ("SELECT t.v:a:b::VARCHAR", "nested or indexed VARIANT path is not supported"),
        ('SELECT v:"A b"', "quoted VARIANT path is not supported"),
        ('SELECT t.v:"A b"::VARCHAR', "quoted VARIANT path is not supported"),
        (
            "SELECT 1 FROM t, LATERAL FLATTEN(INPUT => PARSE_JSON('[1]')) f",
            "FLATTEN form is not supported",
        ),
        ("SELECT 1 FROM t, LATERAL FLATTEN(t.doc) f", "FLATTEN form is not supported"),
        (
            "SELECT 1 FROM t, TABLE(FLATTEN(INPUT => t.doc))",
            "FLATTEN form is not supported",
        ),
    ],
)
def test_unsupported_json_forms_raise(source: str, message: str) -> None:
    with pytest.raises(DialectError, match=re.escape(message) + "$"):
        to_duckdb(source)


def test_cast_after_a_path_is_not_a_colon_chain() -> None:
    assert to_duckdb("SELECT v:a::VARCHAR, v:b") == (
        "SELECT CAST(json_extract_string(v, '$.a') AS VARCHAR), json_extract(v, '$.b')"
    )


def test_paths_in_strings_and_comments_are_not_refused() -> None:
    text = "SELECT 'v:a.b', 'v:a[0]' -- v:a.b"
    assert to_duckdb(text) == text
