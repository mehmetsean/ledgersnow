import re
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgersnow.grants import (
    Grant,
    GrantError,
    check_least_privilege,
    is_write,
    parse_grants,
    schema_of,
    touches_schema,
)
from ledgersnow.sqlcheck import check_text

SQL = Path(__file__).resolve().parent.parent / "sql" / "security"
ROLES_SQL = (SQL / "roles.sql").read_text(encoding="utf-8")
GRANTS_SQL = (SQL / "grants.sql").read_text(encoding="utf-8")
SHIPPED = ROLES_SQL + GRANTS_SQL


def shipped() -> list[Grant]:
    return parse_grants(SHIPPED)


def test_shipped_files_pass_least_privilege() -> None:
    grants = shipped()
    assert len(grants) == 44
    assert check_least_privilege(grants) == []


def test_parse_hand_written_forms() -> None:
    text = (
        "GRANT ROLE a TO ROLE b;"
        "GRANT select, insert ON TABLE db.s.t TO ROLE r WITH GRANT OPTION;"
        "GRANT ALL ON SCHEMA db.s TO ROLE r;"
        "GRANT SELECT ON FUTURE VIEWS IN SCHEMA db.s TO ROLE r;"
        "GRANT OWNERSHIP ON TABLE db.s.t TO ROLE r COPY CURRENT GRANTS;"
        "CREATE ROLE ignored"
    )
    assert parse_grants(text) == [
        Grant("ROLE", "ROLE", "A", "B"),
        Grant("SELECT", "TABLE", "DB.S.T", "R", True),
        Grant("INSERT", "TABLE", "DB.S.T", "R", True),
        Grant("ALL PRIVILEGES", "SCHEMA", "DB.S", "R"),
        Grant("SELECT", "FUTURE VIEWS IN SCHEMA", "DB.S", "R"),
        Grant("OWNERSHIP", "TABLE", "DB.S.T", "R"),
    ]


def test_shipped_roles_hierarchy() -> None:
    roles = {g.role for g in shipped() if g.privilege == "ROLE"}
    assert "SYSADMIN" in roles
    to_sysadmin = {g.object_name for g in shipped() if g.role == "SYSADMIN"}
    assert to_sysadmin == {"LEDGER_LOADER", "LEDGER_ANALYST", "LEDGER_VIEWER"}


def test_every_table_grant_has_a_future_grant() -> None:
    grants = shipped()
    for g in grants:
        if g.object_kind.startswith("ALL "):
            future = Grant(
                g.privilege,
                g.object_kind.replace("ALL", "FUTURE", 1),
                g.object_name,
                g.role,
            )
            assert future in grants, future


def test_accountadmin_never_appears_in_shipped_sql() -> None:
    assert "ACCOUNTADMIN" not in SHIPPED.upper()


def test_roles_file_creates_every_granted_role() -> None:
    created = set(re.findall(r"CREATE ROLE IF NOT EXISTS (\w+);", ROLES_SQL))
    used = {g.role for g in shipped()} | {
        g.object_name for g in shipped() if g.privilege == "ROLE"
    }
    assert used - created == {"SYSADMIN"}


def test_shipped_security_files_pass_text_check() -> None:
    assert check_text(SHIPPED) == []


BAD = [
    (
        "GRANT OWNERSHIP ON TABLE db.core.t TO ROLE LEDGER_LOADER",
        "role LEDGER_LOADER holds OWNERSHIP on TABLE DB.CORE.T",
    ),
    (
        "GRANT SELECT ON TABLE db.core.t TO ROLE PUBLIC",
        "direct grant to PUBLIC: SELECT on TABLE DB.CORE.T",
    ),
    (
        "GRANT ALL PRIVILEGES ON SCHEMA db.raw TO ROLE LEDGER_RAW_WRITE",
        "role LEDGER_RAW_WRITE holds ALL PRIVILEGES on SCHEMA DB.RAW",
    ),
    (
        "GRANT ALL ON SCHEMA db.raw TO ROLE LEDGER_RAW_WRITE",
        "role LEDGER_RAW_WRITE holds ALL PRIVILEGES on SCHEMA DB.RAW",
    ),
    (
        "GRANT ROLE ACCOUNTADMIN TO ROLE LEDGER_LOADER",
        "ACCOUNTADMIN is granted to role LEDGER_LOADER",
    ),
    (
        "GRANT USAGE ON WAREHOUSE OTHER_WH TO ROLE LEDGER_WH_USE",
        "role LEDGER_ANALYST has USAGE on LEDGER_WH, OTHER_WH, needs exactly LEDGER_WH",
    ),
    (
        "GRANT SELECT ON ALL TABLES IN SCHEMA db.MART TO ROLE LEDGER_RAW_WRITE",
        "loader role LEDGER_LOADER has SELECT on MART",
    ),
    (
        "GRANT INSERT ON TABLE db.core.t TO ROLE LEDGER_CORE_READ",
        "reader role LEDGER_ANALYST has INSERT on DB.CORE.T",
    ),
    (
        "GRANT WRITE ON STAGE db.raw.s TO ROLE LEDGER_MART_READ",
        "reader role LEDGER_ANALYST has WRITE on DB.RAW.S",
    ),
    (
        "GRANT SELECT ON ALL TABLES IN DATABASE db TO ROLE LEDGER_RAW_WRITE",
        "loader role LEDGER_LOADER has SELECT on MART",
    ),
    (
        "GRANT SELECT ON FUTURE VIEWS IN DATABASE db TO ROLE LEDGER_CORE_WRITE",
        "loader role LEDGER_LOADER has SELECT on MART",
    ),
    (
        "GRANT MODIFY ON DATABASE db TO ROLE LEDGER_RAW_WRITE",
        "loader role LEDGER_LOADER has MODIFY on MART",
    ),
    (
        "GRANT SELECT ON TABLE t TO ROLE LEDGER_RAW_WRITE",
        "loader role LEDGER_LOADER has SELECT on MART",
    ),
    (
        "GRANT CREATE TABLE ON SCHEMA db.core TO ROLE LEDGER_CORE_READ",
        "reader role LEDGER_ANALYST has CREATE TABLE on DB.CORE",
    ),
    (
        "GRANT CREATE VIEW ON DATABASE db TO ROLE LEDGER_MART_READ",
        "reader role LEDGER_VIEWER has CREATE VIEW on DB",
    ),
    (
        "GRANT MODIFY ON WAREHOUSE LEDGER_WH TO ROLE LEDGER_MART_READ",
        "reader role LEDGER_ANALYST has MODIFY on LEDGER_WH",
    ),
    (
        "GRANT OPERATE ON WAREHOUSE LEDGER_WH TO ROLE LEDGER_MART_READ",
        "reader role LEDGER_VIEWER has OPERATE on LEDGER_WH",
    ),
    (
        "GRANT SELECT ON TABLE db.core.t TO ROLE LEDGER_CORE_READ WITH GRANT OPTION",
        "role LEDGER_CORE_READ holds SELECT on TABLE DB.CORE.T WITH GRANT OPTION",
    ),
    (
        "GRANT ROLE LEDGER_LOADER TO ROLE LEDGER_RAW_WRITE",
        "role cycle through LEDGER_LOADER, LEDGER_RAW_WRITE",
    ),
]


@pytest.mark.parametrize("extra, message", BAD)
def test_negative_case_is_found(extra: str, message: str) -> None:
    found = check_least_privilege(parse_grants(SHIPPED + extra + ";"))
    assert message in found


def test_second_reader_finding_follows_the_role_graph() -> None:
    text = SHIPPED + "GRANT INSERT ON TABLE db.core.t TO ROLE LEDGER_MART_READ;"
    found = check_least_privilege(parse_grants(text))
    assert found == [
        "reader role LEDGER_ANALYST has INSERT on DB.CORE.T",
        "reader role LEDGER_VIEWER has INSERT on DB.CORE.T",
    ]


def test_role_with_no_warehouse_is_found() -> None:
    text = "GRANT SELECT ON TABLE db.core.t TO ROLE R1;"
    assert check_least_privilege(parse_grants(text)) == [
        "role R1 has USAGE on none, needs exactly LEDGER_WH"
    ]


@pytest.mark.parametrize(
    "privilege",
    ["MANAGE GRANTS", "APPLY MASKING POLICY", "APPLY ROW ACCESS POLICY", "CREATE ROLE"],
)
def test_account_level_write_words_flag_a_reader(privilege: str) -> None:
    base = shipped()
    extra = Grant(privilege, "ACCOUNT", "ACCT", "LEDGER_MART_READ")
    found = check_least_privilege([*base, extra])
    assert f"reader role LEDGER_VIEWER has {privilege} on ACCT" in found
    assert f"reader role LEDGER_ANALYST has {privilege} on ACCT" in found


@pytest.mark.parametrize(
    "privilege, expected",
    [
        ("INSERT", True),
        ("MODIFY", True),
        ("MANAGE GRANTS", True),
        ("CREATE SCHEMA", True),
        ("APPLY TAG", True),
        ("CREATE", True),
        ("APPLY", True),
        ("CREATED", False),
        ("SELECT", False),
        ("USAGE", False),
        ("READ", False),
        ("MONITOR", False),
    ],
)
def test_is_write(privilege: str, expected: bool) -> None:
    assert is_write(privilege) is expected


@pytest.mark.parametrize(
    "grant, expected",
    [
        (Grant("SELECT", "ALL TABLES IN DATABASE", "DB", "R"), True),
        (Grant("SELECT", "FUTURE TABLES IN DATABASE", "DB", "R"), True),
        (Grant("MODIFY", "DATABASE", "DB", "R"), True),
        (Grant("USAGE", "DATABASE", "DB", "R"), False),
        (Grant("SELECT", "TABLE", "T", "R"), True),
        (Grant("SELECT", "TABLE", "DB.CORE.T", "R"), False),
        (Grant("SELECT", "TABLE", "DB.MART.T", "R"), True),
        (Grant("USAGE", "WAREHOUSE", "W", "R"), False),
        (Grant("ROLE", "ROLE", "A", "R"), False),
    ],
)
def test_touches_schema(grant: Grant, expected: bool) -> None:
    assert touches_schema(grant, "MART") is expected


def test_with_grant_option_is_parsed_and_owner_is_exempt() -> None:
    text = "GRANT SELECT ON TABLE db.s.t TO ROLE r WITH GRANT OPTION"
    assert parse_grants(text) == [Grant("SELECT", "TABLE", "DB.S.T", "R", True)]
    assert parse_grants(text.replace("ROLE r", "ROLE SYSADMIN"))[0].with_grant_option
    owner = text.replace("ROLE r", "ROLE SYSADMIN")
    found = check_least_privilege(parse_grants(owner))
    assert all("WITH GRANT OPTION" not in f for f in found)
    assert (
        parse_grants("GRANT SELECT ON TABLE db.s.t TO ROLE r")[0].with_grant_option
        is False
    )


def test_custom_warehouse_name() -> None:
    text = SHIPPED.replace("LEDGER_WH", "OTHER_WH")
    assert check_least_privilege(parse_grants(text), warehouse="OTHER_WH") == []
    assert len(check_least_privilege(parse_grants(text))) == 3


def test_role_with_only_an_empty_child_is_not_asked_for_a_warehouse() -> None:
    assert check_least_privilege(parse_grants("GRANT ROLE A TO ROLE B")) == []


def test_owner_may_hold_ownership_and_many_warehouses() -> None:
    text = (
        "GRANT OWNERSHIP ON TABLE db.core.t TO ROLE SYSADMIN;"
        "GRANT USAGE ON WAREHOUSE A TO ROLE SYSADMIN;"
        "GRANT USAGE ON WAREHOUSE B TO ROLE SYSADMIN;"
    )
    assert check_least_privilege(parse_grants(text)) == []
    other = check_least_privilege(parse_grants(text), owner="OWNER_X")
    assert "role SYSADMIN holds OWNERSHIP on TABLE DB.CORE.T" in other


def test_empty_grant_list_is_clean() -> None:
    assert check_least_privilege([]) == []


def test_findings_are_sorted_and_unique() -> None:
    text = SHIPPED + "GRANT ALL ON SCHEMA db.raw TO ROLE PUBLIC;" * 2
    found = check_least_privilege(parse_grants(text))
    assert found == sorted(set(found))


@pytest.mark.parametrize(
    "grant, schema",
    [
        (Grant("SELECT", "TABLE", "DB.MART.T", "R"), "MART"),
        (Grant("USAGE", "SCHEMA", "DB.MART", "R"), "MART"),
        (Grant("USAGE", "SCHEMA", "MART", "R"), "MART"),
        (Grant("SELECT", "FUTURE TABLES IN SCHEMA", "DB.CORE", "R"), "CORE"),
        (Grant("USAGE", "DATABASE", "DB", "R"), None),
        (Grant("USAGE", "WAREHOUSE", "WH", "R"), None),
        (Grant("SELECT", "ALL TABLES IN DATABASE", "DB", "R"), None),
        (Grant("SELECT", "TABLE", "T", "R"), None),
    ],
)
def test_schema_of(grant: Grant, schema: str | None) -> None:
    assert schema_of(grant) == schema


ERRORS = [
    (
        "GRANT SELECT ON TABLE a.b.c TO USER u",
        "grant form is not supported: GRANT SELECT ON TABLE A.B.C TO USER U",
    ),
    (
        "GRANT SELECT ON TABLE a.b.c TO SHARE s",
        "grant form is not supported: GRANT SELECT ON TABLE A.B.C TO SHARE S",
    ),
    (
        "GRANT SELECT ON PROCEDURE p() TO ROLE r",
        "grant object is not supported: GRANT SELECT ON PROCEDURE P() TO ROLE R",
    ),
    (
        "GRANT SELECT ON TABLE a.b.c TO ROLE r, s",
        "grant form is not supported: GRANT SELECT ON TABLE A.B.C TO ROLE R, S",
    ),
    (
        'GRANT SELECT ON TABLE a.b.c TO ROLE "r"',
        'quoted names are not supported: GRANT SELECT ON TABLE A.B.C TO ROLE "R"',
    ),
    (
        "REVOKE SELECT ON TABLE a.b.c FROM ROLE r",
        "REVOKE is not supported: REVOKE SELECT ON TABLE A.B.C FROM ROLE R",
    ),
    (
        "GRANT ON TABLE a.b.c TO ROLE r",
        "grant form is not supported: GRANT ON TABLE A.B.C TO ROLE R",
    ),
    (
        "GRANT SELECT, ON TABLE a.b.c TO ROLE r",
        "empty privilege in: GRANT SELECT, ON TABLE A.B.C TO ROLE R",
    ),
    (
        "GRANT ROLE a TO ROLE b WITH GRANT OPTION",
        "grant form is not supported: GRANT ROLE A TO ROLE B WITH GRANT OPTION",
    ),
    (
        "GRANT SELECT ON ALL TABLES IN WAREHOUSE x TO ROLE r",
        "grant object is not supported: GRANT SELECT ON ALL TABLES IN WAREHOUSE X TO ROLE R",
    ),
]


@pytest.mark.parametrize("text, message", ERRORS)
def test_parse_errors(text: str, message: str) -> None:
    with pytest.raises(GrantError, match=re.escape(message)):
        parse_grants(text)


def test_parse_size_limit() -> None:
    big = "--" + "x" * 1_000_000
    with pytest.raises(
        GrantError, match=re.escape("grant text is larger than 1000000 bytes")
    ):
        parse_grants(big)


def test_parse_lone_surrogate_text() -> None:
    assert parse_grants("\ud800") == []


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=200))
def test_parse_never_raises_other_errors(text: str) -> None:
    try:
        parse_grants(text)
    except GrantError:
        pass


NAMES = st.from_regex(r"[A-Z][A-Z0-9_]{0,10}", fullmatch=True).filter(
    lambda n: n not in {"TO", "ON", "ROLE", "GRANT", "ALL", "FUTURE", "WITH", "IN"}
)
PRIVS = st.sampled_from(["SELECT", "INSERT", "UPDATE", "USAGE", "READ", "OWNERSHIP"])
KINDS = st.sampled_from(["TABLE", "VIEW", "STAGE", "WAREHOUSE", "FILE FORMAT"])


def render(g: Grant) -> str:
    if g.privilege == "ROLE":
        return f"GRANT ROLE {g.object_name} TO ROLE {g.role}"
    return f"GRANT {g.privilege} ON {g.object_kind} {g.object_name} TO ROLE {g.role}"


@settings(max_examples=200, deadline=None)
@given(
    st.lists(
        st.one_of(
            st.builds(Grant, PRIVS, KINDS, NAMES, NAMES),
            st.builds(lambda a, b: Grant("ROLE", "ROLE", a, b), NAMES, NAMES),
        ),
        max_size=8,
    )
)
def test_render_then_parse_gives_the_same_grants(grants: list[Grant]) -> None:
    text = ";\n".join(render(g) for g in grants)
    assert parse_grants(text) == grants
