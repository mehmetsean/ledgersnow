import csv
import re
from pathlib import Path

import duckdb
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from synthbiz.anomalies import UNUSUAL_USERS
from synthbiz.generate import Params, generate
from synthbiz.io import write_dataset

from ledgersnow.migrate import apply, load_migrations
from ledgersnow.policy import PolicyError, install_macros, with_session_roles
from ledgersnow.schema import TABLES
from ledgersnow.sqlcheck import check_text

ROOT = Path(__file__).resolve().parent.parent
POLICIES = ROOT / "sql" / "security" / "policies.sql"
MASK = "***MASKED***"
ANALYST = "LEDGER_ANALYST"
VIEWER = "LEDGER_VIEWER"
LOADER = "LEDGER_LOADER"
COLUMNS = ", ".join(TABLES["journal_lines"].columns)
MASK_CALL = "SELECT SECURITY.mask_created_by(?)"
ROW_CALL = "SELECT SECURITY.rap_source_type(?)"


def new_conn() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    apply(conn, load_migrations(ROOT / "sql" / "migrations"))
    install_macros(conn, POLICIES)
    return conn


@pytest.fixture()
def conn() -> duckdb.DuckDBPyConnection:
    return new_conn()


@pytest.fixture(scope="module")
def planted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("planted")
    write_dataset(generate(Params(seed=42, months=3, anomaly_rate=0.2)), out)
    return out


@pytest.fixture()
def loaded(conn: duckdb.DuckDBPyConnection, planted: Path) -> duckdb.DuckDBPyConnection:
    conn.execute(
        f"INSERT INTO CORE.journal_lines ({COLUMNS}) SELECT {COLUMNS} FROM "
        "read_csv(?, header = true, all_varchar = true, nullstr = '')",
        [str(planted / "journal_lines.csv")],
    )
    return conn


def planted_ids(planted: Path) -> list[str]:
    with (planted / "labels.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return [
        r["row_id"]
        for r in rows
        if r["table"] == "journal_lines" and r["anomaly_type"] == "unusual_user"
    ]


def planted_users(conn: duckdb.DuckDBPyConnection, planted: Path) -> list[str]:
    ids = planted_ids(planted)
    assert len(ids) > 0
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT DISTINCT created_by FROM CORE.journal_lines WHERE line_id IN ({marks})",
        ids,
    ).fetchall()
    return sorted(str(r[0]) for r in rows)


def masked(conn: duckdb.DuckDBPyConnection, value: str | None) -> str | None:
    row = conn.execute(MASK_CALL, [value]).fetchone()
    assert row is not None
    return None if row[0] is None else str(row[0])


def visible(conn: duckdb.DuckDBPyConnection, value: str | None) -> bool:
    row = conn.execute(ROW_CALL, [value]).fetchone()
    assert row is not None
    return bool(row[0])


def test_planted_users_come_from_labels_not_from_the_test(
    loaded: duckdb.DuckDBPyConnection, planted: Path
) -> None:
    users = planted_users(loaded, planted)
    assert users != []
    assert set(users) <= set(UNUSUAL_USERS)


def test_analyst_sees_the_clear_planted_user(
    loaded: duckdb.DuckDBPyConnection, planted: Path
) -> None:
    with_session_roles(loaded, [ANALYST])
    for user in planted_users(loaded, planted):
        assert masked(loaded, user) == user


@pytest.mark.parametrize(
    "roles",
    [
        [],
        [VIEWER],
        [LOADER],
        ["NO_SUCH_ROLE"],
        [VIEWER, LOADER],
        ["X"],
    ],
)
def test_other_roles_and_the_empty_set_see_the_mask(
    loaded: duckdb.DuckDBPyConnection, planted: Path, roles: list[str]
) -> None:
    with_session_roles(loaded, roles)
    users = planted_users(loaded, planted)
    assert users != []
    for user in users:
        assert masked(loaded, user) == MASK


def test_analyst_with_other_roles_still_sees_clear(
    loaded: duckdb.DuckDBPyConnection, planted: Path
) -> None:
    with_session_roles(loaded, [VIEWER, ANALYST, LOADER])
    for user in planted_users(loaded, planted):
        assert masked(loaded, user) == user


def test_whole_column_clear_for_analyst_and_masked_for_viewer(
    loaded: duckdb.DuckDBPyConnection,
) -> None:
    total = loaded.execute("SELECT count(*) FROM CORE.journal_lines").fetchone()
    assert total is not None and total[0] > 0
    sql = (
        "SELECT count(*) FROM CORE.journal_lines WHERE "
        "SECURITY.mask_created_by(created_by) IS NOT DISTINCT FROM created_by"
    )
    with_session_roles(loaded, [ANALYST])
    assert loaded.execute(sql).fetchone() == total
    with_session_roles(loaded, [VIEWER])
    assert loaded.execute(sql).fetchone() == (0,)


def test_null_created_by_is_masked_for_other_roles(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    with_session_roles(conn, [VIEWER])
    assert masked(conn, None) == MASK
    with_session_roles(conn, [ANALYST])
    assert masked(conn, None) is None


FIXTURE = [
    ("L1", "MANUAL"),
    ("L2", "OPENING"),
    ("L3", "AP_INVOICE"),
    ("L4", "AR_RECEIPT"),
    ("L5", "NOT_MAPPED"),
]


def fixture_count(conn: duckdb.DuckDBPyConnection, roles: list[str]) -> int:
    for line_id, source in FIXTURE:
        conn.execute(
            "INSERT INTO CORE.journal_lines (line_id, source_type) VALUES (?, ?)",
            [line_id, source],
        )
    with_session_roles(conn, roles)
    row = conn.execute(
        "SELECT count(*) FROM CORE.journal_lines WHERE "
        "SECURITY.rap_source_type(source_type)"
    ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.parametrize(
    "roles, expected",
    [
        ([VIEWER], 2),
        ([ANALYST], 4),
        ([LOADER], 4),
        ([VIEWER, ANALYST], 4),
        ([], 0),
        (["NO_SUCH_ROLE"], 0),
    ],
)
def test_row_access_count_by_role_on_a_hand_fixture(
    conn: duckdb.DuckDBPyConnection, roles: list[str], expected: int
) -> None:
    assert fixture_count(conn, roles) == expected


def test_row_access_on_the_planted_ledger_matches_the_map(
    loaded: duckdb.DuckDBPyConnection, planted: Path
) -> None:
    with (planted / "journal_lines.csv").open(encoding="utf-8", newline="") as handle:
        sources = [r["source_type"] for r in csv.DictReader(handle)]
    map_rows = loaded.execute(
        "SELECT role_name, allowed_source_type FROM SECURITY.role_source_map"
    ).fetchall()
    for role in [VIEWER, ANALYST, LOADER]:
        allowed = {s for r, s in map_rows if r == role}
        expected = sum(1 for s in sources if s in allowed)
        with_session_roles(loaded, [role])
        row = loaded.execute(
            "SELECT count(*) FROM CORE.journal_lines WHERE "
            "SECURITY.rap_source_type(source_type)"
        ).fetchone()
        assert row == (expected,)
        assert expected > 0
    assert len(sources) > 0


def test_viewer_sees_fewer_rows_than_analyst_on_the_planted_ledger(
    loaded: duckdb.DuckDBPyConnection,
) -> None:
    counts = []
    for role in [VIEWER, ANALYST]:
        with_session_roles(loaded, [role])
        row = loaded.execute(
            "SELECT count(*) FROM CORE.journal_lines WHERE "
            "SECURITY.rap_source_type(source_type)"
        ).fetchone()
        assert row is not None
        counts.append(row[0])
    total = loaded.execute("SELECT count(*) FROM CORE.journal_lines").fetchone()
    assert counts[1] == (total or (0,))[0]
    assert 0 < counts[0] < counts[1]


def test_every_planted_source_type_is_mapped_for_analyst_and_loader(
    loaded: duckdb.DuckDBPyConnection,
) -> None:
    rows = loaded.execute(
        "SELECT DISTINCT source_type FROM CORE.journal_lines"
    ).fetchall()
    sources = {str(r[0]) for r in rows}
    assert len(sources) > 1
    for role in [ANALYST, LOADER]:
        mapped = loaded.execute(
            "SELECT allowed_source_type FROM SECURITY.role_source_map WHERE role_name = ?",
            [role],
        ).fetchall()
        assert sources <= {str(r[0]) for r in mapped}


def test_map_columns_do_not_share_names_with_ledger_columns(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'SECURITY' AND table_name = 'role_source_map'"
    ).fetchall()
    names = {str(r[0]) for r in rows}
    assert names == {"role_name", "allowed_source_type"}
    assert names.isdisjoint(TABLES["journal_lines"].columns)


def test_null_source_type_is_not_visible(conn: duckdb.DuckDBPyConnection) -> None:
    with_session_roles(conn, [ANALYST])
    assert visible(conn, None) is False
    assert visible(conn, "MANUAL") is True


def test_session_roles_are_replaced_not_added(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    with_session_roles(conn, [ANALYST])
    with_session_roles(conn, [VIEWER])
    assert masked(conn, "x") == MASK
    with_session_roles(conn, [VIEWER, VIEWER])
    rows = conn.execute("SELECT role_name FROM META.session_roles").fetchall()
    assert rows == [(VIEWER,)]


@pytest.mark.parametrize("role", ["", "analyst", "A B", "A;B", "1A", "A'B", "A" * 256])
def test_bad_session_role_is_refused(
    conn: duckdb.DuckDBPyConnection, role: str
) -> None:
    with pytest.raises(
        PolicyError,
        match=re.escape("session role must be upper case letters, digits, _"),
    ):
        with_session_roles(conn, [role])


def test_bad_role_leaves_the_old_roles(conn: duckdb.DuckDBPyConnection) -> None:
    with_session_roles(conn, [ANALYST])
    with pytest.raises(
        PolicyError,
        match=re.escape("session role must be upper case letters, digits, _"),
    ):
        with_session_roles(conn, [VIEWER, "bad"])
    assert masked(conn, "x") == "x"


def test_with_session_roles_works_before_install() -> None:
    bare = duckdb.connect()
    with_session_roles(bare, [ANALYST])
    assert bare.execute("SELECT role_name FROM META.session_roles").fetchall() == [
        (ANALYST,)
    ]


def test_install_returns_both_macro_names(conn: duckdb.DuckDBPyConnection) -> None:
    assert install_macros(conn, POLICIES) == [
        "SECURITY.mask_created_by",
        "SECURITY.rap_source_type",
    ]


def test_macro_comes_from_the_file(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    text = POLICIES.read_text(encoding="utf-8").replace("'***MASKED***'", "'HIDDEN'")
    changed = tmp_path / "p.sql"
    changed.write_text(text, encoding="utf-8")
    install_macros(conn, changed)
    with_session_roles(conn, [])
    assert masked(conn, "bob") == "HIDDEN"


def test_policy_file_attaches_what_the_macros_and_tables_have() -> None:
    text = POLICIES.read_text(encoding="utf-8")
    assert len(re.findall(r"ADD ROW ACCESS POLICY", text)) == 1
    mask = re.findall(r"MODIFY COLUMN (\w+) SET MASKING POLICY ([\w.]+);", text)
    rap = re.findall(r"ADD ROW ACCESS POLICY ([\w.]+) ON \((\w+)\);", text)
    assert mask == [("created_by", "SECURITY.mask_created_by")]
    assert rap == [("SECURITY.rap_source_type", "source_type")]
    assert set(TABLES["journal_lines"].columns) >= {"created_by", "source_type"}
    assert "ALTER TABLE CORE.journal_lines" in text
    assert check_text(text) == []


def test_policy_return_types_are_checked_as_text() -> None:
    text = POLICIES.read_text(encoding="utf-8")
    wrong = text.replace("RETURNS VARCHAR", "RETURNS NUMBER", 1)
    assert [f.message for f in check_text(wrong)] == [
        "masking policy return type differs from the first argument type"
    ]
    rap = text.replace("RETURNS BOOLEAN", "RETURNS VARCHAR", 1)
    assert [f.message for f in check_text(rap)] == [
        "row access policy must have AS (args) RETURNS BOOLEAN ->"
    ]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "p.sql"
    path.write_text(text, encoding="utf-8")
    return path


def test_install_refuses_a_missing_file(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    with pytest.raises(
        PolicyError,
        match=re.escape("cannot read policy file: No such file or directory"),
    ):
        install_macros(conn, tmp_path / "none.sql")


def test_install_refuses_a_folder(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    with pytest.raises(
        PolicyError, match=re.escape("policy file is not a regular file")
    ):
        install_macros(conn, tmp_path)


def test_install_refuses_a_link(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    real = write(tmp_path, "-- x\n")
    (tmp_path / "link.sql").symlink_to(real)
    with pytest.raises(
        PolicyError, match=re.escape("policy file is not a regular file")
    ):
        install_macros(conn, tmp_path / "link.sql")


def test_install_refuses_a_big_file(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(tmp_path, "--" + "x" * 1_000_000)
    with pytest.raises(
        PolicyError, match=re.escape("policy file is larger than 1000000 bytes")
    ):
        install_macros(conn, path)


def test_install_reads_at_most_one_byte_over_the_limit(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(tmp_path, "-- " + "x" * 999_996 + "\n")
    assert path.stat().st_size == 1_000_000
    with pytest.raises(PolicyError, match=re.escape("policy file has no policy")):
        install_macros(conn, path)
    path.write_text("-- " + "x" * 999_997 + "\n", encoding="utf-8")
    with pytest.raises(
        PolicyError, match=re.escape("policy file is larger than 1000000 bytes")
    ):
        install_macros(conn, path)


def test_install_refuses_bad_utf8(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = tmp_path / "p.sql"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(PolicyError, match=re.escape("policy file is not valid UTF-8")):
        install_macros(conn, path)


def test_install_refuses_other_statements(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(tmp_path, "CREATE TABLE SECURITY.x (a VARCHAR)")
    with pytest.raises(
        PolicyError,
        match=re.escape("policy file has a statement of kind CREATE TABLE"),
    ):
        install_macros(conn, path)


def test_install_refuses_a_file_with_no_policy(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(tmp_path, "-- nothing")
    with pytest.raises(PolicyError, match=re.escape("policy file has no policy")):
        install_macros(conn, path)


def test_install_refuses_a_name_without_schema(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(
        tmp_path,
        "CREATE MASKING POLICY m AS (v VARCHAR) RETURNS VARCHAR -> v",
    )
    with pytest.raises(
        PolicyError,
        match=re.escape("policy header must be NAME AS (args) RETURNS TYPE -> body"),
    ):
        install_macros(conn, path)


def test_install_refuses_unreadable_arguments(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(
        tmp_path,
        "CREATE MASKING POLICY SECURITY.m AS () RETURNS VARCHAR -> 'x'",
    )
    with pytest.raises(PolicyError, match=re.escape("policy arguments cannot be read")):
        install_macros(conn, path)


def test_install_reports_a_body_that_does_not_run(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(
        tmp_path,
        "CREATE MASKING POLICY SECURITY.m AS (v VARCHAR) RETURNS VARCHAR -> CASE WHEN",
    )
    with pytest.raises(
        PolicyError, match=re.escape("policy SECURITY.m does not run on DuckDB: ")
    ):
        install_macros(conn, path)


def test_install_accepts_two_arguments_and_typed_names(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    path = write(
        tmp_path,
        "CREATE OR REPLACE MASKING POLICY SECURITY.two AS "
        "(v VARCHAR(20), flag VARCHAR) RETURNS VARCHAR(20) -> "
        "CASE WHEN flag = 'Y' THEN v ELSE 'x' END",
    )
    assert install_macros(conn, path) == ["SECURITY.two"]
    row = conn.execute("SELECT SECURITY.two('a', 'Y'), SECURITY.two('a', 'N')")
    assert row.fetchone() == ("a", "x")


TEXT = st.text(alphabet=st.characters(codec="utf-8", blacklist_characters="\x00"))
ROLE_NAMES = st.sampled_from([ANALYST, VIEWER, LOADER, "OTHER", "X1"])
PROP_CONN = new_conn()


@settings(max_examples=300, deadline=None)
@given(value=TEXT, roles=st.lists(ROLE_NAMES, max_size=4))
def test_masking_property(value: str, roles: list[str]) -> None:
    with_session_roles(PROP_CONN, roles)
    out = masked(PROP_CONN, value)
    if ANALYST in roles:
        assert out == value
    else:
        assert out == MASK
        assert out != value or value == MASK
