import os
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from ledgersnow.sqlcheck import (
    KNOWN_START,
    MAX_FILE_BYTES,
    check_file,
    check_statement,
    check_text,
    kind_of,
    main,
)

SUSPEND_MSG = (
    "AUTO_SUSPEND must be a whole number of seconds from 1 to 86400 "
    "(0 and NULL never suspend)"
)
NOT_CLONE = "AT or BEFORE clause in a statement that writes and is not a clone"

GOOD = {
    "stream": "CREATE OR REPLACE STREAM RAW.s ON TABLE RAW.t",
    "stream_append": "CREATE STREAM IF NOT EXISTS RAW.s2 ON TABLE RAW.t APPEND_ONLY = TRUE",
    "stream_clone": "CREATE STREAM RAW.s3 CLONE RAW.s",
    "task_root": (
        "CREATE OR REPLACE TASK META.root WAREHOUSE = WH SCHEDULE = '5 MINUTE' "
        "WHEN SYSTEM$STREAM_HAS_DATA('RAW.s') AS CALL META.p()"
    ),
    "task_child": "CREATE TASK META.child WAREHOUSE = WH AFTER META.root AS CALL META.q()",
    "dynamic_table": (
        "CREATE OR REPLACE DYNAMIC TABLE MART.dt TARGET_LAG = '1 minute' "
        "WAREHOUSE = WH REFRESH_MODE = INCREMENTAL AS SELECT period FROM CORE.t"
    ),
    "dynamic_downstream": (
        "CREATE DYNAMIC TABLE MART.dt TARGET_LAG = DOWNSTREAM WAREHOUSE = WH "
        "AS SELECT 1"
    ),
    "masking": (
        "CREATE OR REPLACE MASKING POLICY SECURITY.m AS (val VARCHAR) "
        "RETURNS VARCHAR -> CASE WHEN IS_ROLE_IN_SESSION('A') THEN val ELSE '*' END"
    ),
    "masking_typed": (
        "CREATE MASKING POLICY SECURITY.m AS (val VARCHAR(20), r VARCHAR) "
        "RETURNS VARCHAR(20) -> val"
    ),
    "row_access": (
        "CREATE OR REPLACE ROW ACCESS POLICY SECURITY.rap AS (src VARCHAR) "
        "RETURNS BOOLEAN -> EXISTS (SELECT 1 FROM SECURITY.m WHERE r = CURRENT_ROLE())"
    ),
    "pipe": (
        "CREATE OR REPLACE PIPE RAW.p AUTO_INGEST = FALSE AS COPY INTO RAW.t "
        "FROM @RAW.st FILE_FORMAT = (FORMAT_NAME = 'RAW.ff')"
    ),
    "resource_monitor": (
        "CREATE OR REPLACE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 TRIGGERS "
        "ON 50 PERCENT DO NOTIFY ON 90 PERCENT DO SUSPEND "
        "ON 100 PERCENT DO SUSPEND_IMMEDIATE"
    ),
    "role": "CREATE ROLE IF NOT EXISTS loader",
    "alter_task": "ALTER TASK META.root RESUME",
    "alter_task_set": "ALTER TASK META.root SET WAREHOUSE = WH2",
    "alter_mask": (
        "ALTER TABLE CORE.t MODIFY COLUMN memo SET MASKING POLICY SECURITY.m"
    ),
    "alter_rap": "ALTER TABLE CORE.t ADD ROW ACCESS POLICY SECURITY.rap ON (a, b)",
    "alter_rap_drop": "ALTER TABLE CORE.t DROP ROW ACCESS POLICY SECURITY.rap",
    "alter_table_plain": "ALTER TABLE CORE.t ADD COLUMN x VARCHAR",
    "table": "CREATE TABLE IF NOT EXISTS CORE.t (a VARCHAR, b NUMBER(18,0))",
    "schema": "CREATE SCHEMA IF NOT EXISTS RAW",
    "warehouse": (
        "CREATE WAREHOUSE IF NOT EXISTS wh WITH WAREHOUSE_SIZE = XSMALL "
        "AUTO_SUSPEND = 60 AUTO_RESUME = TRUE"
    ),
    "alter_warehouse_monitor": "ALTER WAREHOUSE wh SET RESOURCE_MONITOR = rm",
    "alter_warehouse_suspend": "ALTER WAREHOUSE IF EXISTS wh SUSPEND",
    "alter_warehouse_resume": "ALTER WAREHOUSE wh RESUME IF SUSPENDED",
    "clone": "CREATE DATABASE c CLONE d",
    "clone_at": "CREATE DATABASE c CLONE d AT (OFFSET => -60)",
    "clone_before": "CREATE DATABASE c CLONE d BEFORE (OFFSET => -1)",
    "swap": "ALTER DATABASE a SWAP WITH b",
    "clone_schema": "CREATE SCHEMA IF NOT EXISTS s CLONE t AT (OFFSET => -5)",
    "clone_table": "CREATE OR REPLACE TABLE t CLONE u BEFORE (STATEMENT => 'x')",
    "warehouse_quoted_size": (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = 'X-Small' AUTO_SUSPEND = 60 AUTO_RESUME = TRUE"
    ),
    "warehouse_quoted_plain": (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = 'xsmall' AUTO_SUSPEND = 60 AUTO_RESUME = TRUE"
    ),
    "alter_warehouse_size": "ALTER WAREHOUSE wh SET WAREHOUSE_SIZE = '2X-Large' MAX_CLUSTER_COUNT = 300",
    "monitor_dated": (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = DAILY "
        "START_TIMESTAMP = '2026-12-01 00:00' TRIGGERS ON 50 PERCENT DO NOTIFY"
    ),
    "monitor_zone_name": (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = DAILY "
        "START_TIMESTAMP = '2026-12-01 00:00 UTC' TRIGGERS ON 50 PERCENT DO NOTIFY"
    ),
    "monitor_zone_offset": (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = DAILY "
        "START_TIMESTAMP = '2026-12-01 00:00:00 -08:00' "
        "END_TIMESTAMP = '2027-01-01' TRIGGERS ON 50 PERCENT DO NOTIFY"
    ),
    "monitor_date_only": (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = WEEKLY "
        "START_TIMESTAMP = '2026-12-01' TRIGGERS ON 50 PERCENT DO NOTIFY"
    ),
    "warehouse_initially_true": (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 "
        "AUTO_RESUME = TRUE INITIALLY_SUSPENDED = TRUE"
    ),
    "warehouse_initially_false": (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 "
        "AUTO_RESUME = TRUE INITIALLY_SUSPENDED = false"
    ),
    "monitor_never": (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = NEVER "
        "TRIGGERS ON 50 PERCENT DO NOTIFY"
    ),
    "clone_max": "CREATE DATABASE c CLONE d AT (OFFSET => -86400)",
    "monitor_over_100": (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA=2.5 TRIGGERS "
        "ON 120 PERCENT DO NOTIFY ON 150 PERCENT DO SUSPEND"
    ),
    "warehouse_no_spaces": (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE=SMALL AUTO_SUSPEND=60 AUTO_RESUME=TRUE"
    ),
    "read_at": "SELECT COUNT(*) FROM CORE.t AT (OFFSET => -60)",
    "string_with_at": "INSERT INTO t VALUES ('x AT (OFFSET => -1)')",
    "grant": "GRANT USAGE ON SCHEMA RAW TO ROLE loader",
    "procedure": (
        "CREATE OR REPLACE PROCEDURE META.p(period VARCHAR) RETURNS VARCHAR "
        "LANGUAGE PYTHON RUNTIME_VERSION = '3.12' "
        "PACKAGES = ('snowflake-snowpark-python') "
        "IMPORTS = ('@RAW.st/m.py') HANDLER = 'm.run'"
    ),
    "function": (
        "CREATE FUNCTION META.f(d NUMBER) RETURNS VARCHAR LANGUAGE PYTHON "
        "RUNTIME_VERSION = '3.12' IMPORTS = ('@RAW.st/m.py') HANDLER = 'm.run'"
    ),
}


@pytest.mark.parametrize("name", sorted(GOOD))
def test_good_statement_has_no_findings(name: str) -> None:
    assert check_statement(GOOD[name]) == []


BAD = [
    (
        "CREATE STREAM RAW.s",
        "CREATE STREAM",
        "stream has no source object (expected ON TABLE name)",
    ),
    (
        "CREATE TASK META.t WAREHOUSE = WH SCHEDULE = '5 MINUTE' AS CALL META.p()",
        "CREATE TASK",
        "root task has no WHEN condition",
    ),
    (
        "CREATE TASK META.c WAREHOUSE = WH SCHEDULE = '5 MINUTE' AFTER META.r "
        "WHEN X AS CALL META.p()",
        "CREATE TASK",
        "task has SCHEDULE and AFTER (only the root task has a schedule)",
    ),
    (
        "CREATE TASK META.c WAREHOUSE = WH AS CALL META.p()",
        "CREATE TASK",
        "task has neither SCHEDULE nor AFTER",
    ),
    (
        "CREATE TASK META.c WAREHOUSE = WH AFTER META.r",
        "CREATE TASK",
        "task has no AS body",
    ),
    (
        "CREATE DYNAMIC TABLE MART.d TARGET_LAG = '59 seconds' WAREHOUSE = WH AS SELECT 1",
        "CREATE DYNAMIC TABLE",
        "TARGET_LAG is below 60 seconds",
    ),
    (
        "CREATE DYNAMIC TABLE MART.d WAREHOUSE = WH AS SELECT 1",
        "CREATE DYNAMIC TABLE",
        "dynamic table has no TARGET_LAG",
    ),
    (
        "CREATE DYNAMIC TABLE MART.d TARGET_LAG = 'soon' WAREHOUSE = WH AS SELECT 1",
        "CREATE DYNAMIC TABLE",
        "TARGET_LAG is not a lag string or DOWNSTREAM",
    ),
    (
        "CREATE DYNAMIC TABLE MART.d TARGET_LAG = '2 minutes' AS SELECT 1",
        "CREATE DYNAMIC TABLE",
        "dynamic table has no WAREHOUSE",
    ),
    (
        "CREATE DYNAMIC TABLE MART.d TARGET_LAG = '2 minutes' WAREHOUSE = WH",
        "CREATE DYNAMIC TABLE",
        "dynamic table has no AS query",
    ),
    (
        "CREATE MASKING POLICY SECURITY.m AS (v VARCHAR) RETURNS NUMBER -> 1",
        "CREATE MASKING POLICY",
        "masking policy return type differs from the first argument type",
    ),
    (
        "CREATE MASKING POLICY SECURITY.m AS (v VARCHAR(20)) RETURNS VARCHAR -> v",
        "CREATE MASKING POLICY",
        "masking policy return type differs from the first argument type",
    ),
    (
        "CREATE MASKING POLICY SECURITY.m AS v RETURNS VARCHAR -> v",
        "CREATE MASKING POLICY",
        "masking policy header not recognized (AS (arg TYPE) RETURNS TYPE ->)",
    ),
    (
        "CREATE ROW ACCESS POLICY SECURITY.r AS (s VARCHAR) RETURNS VARCHAR -> s",
        "CREATE ROW ACCESS POLICY",
        "row access policy must have AS (args) RETURNS BOOLEAN ->",
    ),
    (
        "GRANT SELECT ON TABLE RAW.t TO USER u",
        "GRANT",
        "grant form is not supported",
    ),
    (
        "GRANT SELECT ON PROCEDURE p() TO ROLE r",
        "GRANT",
        "grant object is not supported",
    ),
    (
        "GRANT SELECT ON TABLE RAW.t TO ROLE ACCOUNTADMIN",
        "GRANT",
        "grant target must not be ACCOUNTADMIN",
    ),
    (
        "grant usage on schema RAW to role public",
        "GRANT",
        "grant target must not be PUBLIC",
    ),
    (
        "GRANT ROLE r TO ROLE PUBLIC",
        "GRANT",
        "grant target must not be PUBLIC",
    ),
    (
        "GRANT ROLE ACCOUNTADMIN TO ROLE r",
        "GRANT",
        "role ACCOUNTADMIN must not be granted",
    ),
    (
        "REVOKE SELECT ON TABLE RAW.t FROM ROLE r",
        "REVOKE",
        "REVOKE is not supported",
    ),
    (
        "CREATE PIPE RAW.p AUTO_INGEST = FALSE",
        "CREATE PIPE",
        "pipe has no AS COPY INTO statement",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "resource monitor has no CREDIT_QUOTA",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5",
        "CREATE RESOURCE MONITOR",
        "resource monitor has no trigger (ON n PERCENT DO action)",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 0 TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "CREDIT_QUOTA must be above 0",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 TRIGGERS ON 50 PERCENT DO NOTIFY ON 90 PERCENT DO STOP",
        "CREATE RESOURCE MONITOR",
        "trigger action STOP is not NOTIFY, SUSPEND or SUSPEND_IMMEDIATE",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = MONTHLY TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "resource monitor has FREQUENCY but no START_TIMESTAMP",
    ),
    (
        "CREATE WAREHOUSE wh WITH AUTO_SUSPEND = 60 AUTO_RESUME = TRUE",
        "CREATE WAREHOUSE",
        "warehouse has no WAREHOUSE_SIZE",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_RESUME = TRUE",
        "CREATE WAREHOUSE",
        "warehouse has no AUTO_SUSPEND",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60",
        "CREATE WAREHOUSE",
        "warehouse has no AUTO_RESUME",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 0 AUTO_RESUME = TRUE",
        "CREATE WAREHOUSE",
        SUSPEND_MSG,
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = NULL AUTO_RESUME = TRUE",
        "CREATE WAREHOUSE",
        SUSPEND_MSG,
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = FALSE",
        "CREATE WAREHOUSE",
        "AUTO_RESUME must be TRUE",
    ),
    (
        "ALTER WAREHOUSE wh SET AUTO_SUSPEND = 0",
        "ALTER WAREHOUSE",
        SUSPEND_MSG,
    ),
    (
        "ALTER WAREHOUSE wh DROP",
        "ALTER WAREHOUSE",
        "alter warehouse must be SET, SUSPEND or RESUME",
    ),
    (
        "CREATE DATABASE c CLONE d AT (OFFSET => 60)",
        "CREATE DATABASE",
        "clone time travel clause must be OFFSET => -n",
    ),
    (
        "CREATE DATABASE c CLONE d AT (OFFSET => -0)",
        "CREATE DATABASE",
        "clone offset must be from 1 to 86400 seconds",
    ),
    (
        "CREATE DATABASE c CLONE d AT (OFFSET => -86401)",
        "CREATE DATABASE",
        "clone offset must be from 1 to 86400 seconds",
    ),
    (
        "CREATE DATABASE c CLONE d AT (OFFSET => -99999999)",
        "CREATE DATABASE",
        "clone offset must be from 1 to 86400 seconds",
    ),
    (
        "CREATE OR REPLACE DATABASE c CLONE d AT (OFFSET => -60)",
        "CREATE DATABASE",
        "a clone with a time travel clause must not use OR REPLACE",
    ),
    (
        "CREATE TABLE t AS SELECT 1 AS clone FROM u AT (OFFSET => -5)",
        "CREATE TABLE",
        NOT_CLONE,
    ),
    (
        "CREATE VIEW v AS SELECT * FROM u AT (OFFSET => -5)",
        "CREATE VIEW",
        NOT_CLONE,
    ),
    (
        "CREATE TABLE t AS SELECT * FROM u BEFORE (STATEMENT => 'x')",
        "CREATE TABLE",
        NOT_CLONE,
    ),
    (
        "INSERT INTO t SELECT * FROM u AT(OFFSET=>-5)",
        "INSERT",
        NOT_CLONE,
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = BOGUS AUTO_SUSPEND = 60 AUTO_RESUME = TRUE",
        "CREATE WAREHOUSE",
        "unknown WAREHOUSE_SIZE BOGUS",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE=XSMALL AUTO_SUSPEND=0 AUTO_RESUME=TRUE",
        "CREATE WAREHOUSE",
        SUSPEND_MSG,
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 1e3 TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "CREDIT_QUOTA must be a plain number such as 10 or 2.5",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA=0 TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "CREDIT_QUOTA must be above 0",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 TRIGGERS ON 50 PERCENT DO NOTIFY, ON 90 PERCENT DO SUSPEND",
        "CREATE RESOURCE MONITOR",
        "triggers are not separated by commas",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 TRIGGERS ON 0 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "trigger percent must be a number above 0, got 0",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 TRIGGERS ON 1e2 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "trigger percent must be a number above 0, got 1E2",
    ),
    (
        "CREATE TASK t SCHEDULE='1 MINUTE' AFTER r AS SELECT 1",
        "CREATE TASK",
        "task has SCHEDULE and AFTER (only the root task has a schedule)",
    ),
    (
        "CREATE DYNAMIC TABLE d TARGET_LAG='30 seconds' WAREHOUSE=w AS SELECT 1",
        "CREATE DYNAMIC TABLE",
        "TARGET_LAG is below 60 seconds",
    ),
    (
        "CREATE DATABASE c AT (OFFSET => -60)",
        "CREATE DATABASE",
        "AT or BEFORE clause in a statement that writes and is not a clone",
    ),
    (
        "INSERT INTO t SELECT * FROM s AT (OFFSET => -60)",
        "INSERT",
        "AT or BEFORE clause in a statement that writes and is not a clone",
    ),
    (
        "MERGE INTO t USING s BEFORE(STATEMENT => 'x') ON t.a = s.a WHEN MATCHED THEN DELETE",
        "MERGE",
        "AT or BEFORE clause in a statement that writes and is not a clone",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 86401 AUTO_RESUME = TRUE",
        "CREATE WAREHOUSE",
        SUSPEND_MSG,
    ),
    (
        "ALTER WAREHOUSE wh SET AUTO_SUSPEND = 1.5",
        "ALTER WAREHOUSE",
        SUSPEND_MSG,
    ),
    (
        "ALTER WAREHOUSE wh SET WAREHOUSE_SIZE = BOGUS",
        "ALTER WAREHOUSE",
        "unknown WAREHOUSE_SIZE BOGUS",
    ),
    (
        "ALTER WAREHOUSE wh SET WAREHOUSE_SIZE = 'HUGE'",
        "ALTER WAREHOUSE",
        "unknown WAREHOUSE_SIZE 'HUGE'",
    ),
    (
        "ALTER WAREHOUSE wh SET MAX_CLUSTER_COUNT = 0",
        "ALTER WAREHOUSE",
        "MAX_CLUSTER_COUNT must be a whole number from 1 to 300",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE MAX_CLUSTER_COUNT = 301",
        "CREATE WAREHOUSE",
        "MAX_CLUSTER_COUNT must be a whole number from 1 to 300",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = HOURLY START_TIMESTAMP = IMMEDIATELY TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "FREQUENCY must be DAILY, WEEKLY, MONTHLY, YEARLY or NEVER",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = MONTHLY START_TIMESTAMP = SOON TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "START_TIMESTAMP must be IMMEDIATELY or a quoted timestamp",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 START_TIMESTAMP = 'tomorrow' TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "START_TIMESTAMP must be IMMEDIATELY or a quoted timestamp",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 FREQUENCY = DAILY START_TIMESTAMP = '2026-12-01 00:00 UTC TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "START_TIMESTAMP must be IMMEDIATELY or a quoted timestamp",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 START_TIMESTAMP = '2026-12-01 next week' TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "START_TIMESTAMP must be IMMEDIATELY or a quoted timestamp",
    ),
    (
        "CREATE RESOURCE MONITOR rm WITH CREDIT_QUOTA = 5 END_TIMESTAMP = IMMEDIATELY TRIGGERS ON 50 PERCENT DO NOTIFY",
        "CREATE RESOURCE MONITOR",
        "END_TIMESTAMP must be a quoted timestamp",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE INITIALLY_SUSPENDED = YES",
        "CREATE WAREHOUSE",
        "INITIALLY_SUSPENDED must be TRUE or FALSE",
    ),
    (
        "CREATE WAREHOUSE wh WITH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE INITIALLY_SUSPENDED = 'TRUE'",
        "CREATE WAREHOUSE",
        "INITIALLY_SUSPENDED must be TRUE or FALSE",
    ),
    (
        "ALTER WAREHOUSE wh SET INITIALLY_SUSPENDED = TRUE",
        "ALTER WAREHOUSE",
        "INITIALLY_SUSPENDED applies only to CREATE WAREHOUSE",
    ),
    (
        "CREATE DATABASE a CLONE a",
        "CREATE DATABASE",
        "a clone needs a name different from its source",
    ),
    (
        "CREATE OR REPLACE TABLE s.t CLONE s.t",
        "CREATE TABLE",
        "a clone needs a name different from its source",
    ),
    (
        "ALTER DATABASE a SWAP WITH a",
        "ALTER DATABASE",
        "a swap needs two different database names",
    ),
    (
        "ALTER DATABASE a SWAP b",
        "ALTER DATABASE",
        "alter database must be SWAP WITH, RENAME TO, SET or UNSET",
    ),
    (
        "CREATE ROLE a b",
        "CREATE ROLE",
        "role statement must be CREATE ROLE name",
    ),
    (
        "ALTER TASK META.t",
        "ALTER TASK",
        "alter task must end in RESUME, SUSPEND, REFRESH or SET, UNSET, MODIFY",
    ),
    (
        "ALTER TABLE CORE.t SET MASKING POLICY SECURITY.m",
        "ALTER TABLE POLICY",
        "alter table policy statement not recognized",
    ),
    (
        "CREATE PROCEDURE META.p(period VARCHAR) LANGUAGE PYTHON RUNTIME_VERSION = '3.12' PACKAGES = ('snowflake-snowpark-python') IMPORTS = ('@RAW.st/m.py') HANDLER = 'm.run'",
        "CREATE PROCEDURE",
        "routine has no RETURNS",
    ),
    (
        "CREATE PROCEDURE META.p(period VARCHAR) RETURNS VARCHAR LANGUAGE SQL RUNTIME_VERSION = '3.12' PACKAGES = ('snowflake-snowpark-python') IMPORTS = ('@RAW.st/m.py') HANDLER = 'm.run'",
        "CREATE PROCEDURE",
        "routine must be LANGUAGE PYTHON",
    ),
    (
        "CREATE PROCEDURE META.p(period VARCHAR) RETURNS VARCHAR LANGUAGE PYTHON PACKAGES = ('snowflake-snowpark-python') IMPORTS = ('@RAW.st/m.py') HANDLER = 'm.run'",
        "CREATE PROCEDURE",
        "routine has no RUNTIME_VERSION",
    ),
    (
        "CREATE PROCEDURE META.p(period VARCHAR) RETURNS VARCHAR LANGUAGE PYTHON RUNTIME_VERSION = '3.12' PACKAGES = ('snowflake-snowpark-python') HANDLER = 'm.run'",
        "CREATE PROCEDURE",
        "routine needs IMPORTS of one stage file ending in .py",
    ),
    (
        "CREATE PROCEDURE META.p(period VARCHAR) RETURNS VARCHAR LANGUAGE PYTHON RUNTIME_VERSION = '3.12' PACKAGES = ('snowflake-snowpark-python') IMPORTS = ('@RAW.st/m.py') HANDLER = 'run'",
        "CREATE PROCEDURE",
        "routine HANDLER must be 'module.function'",
    ),
    (
        "CREATE PROCEDURE META.p(period VARCHAR) RETURNS VARCHAR LANGUAGE PYTHON RUNTIME_VERSION = '3.12' PACKAGES = ('numpy') IMPORTS = ('@RAW.st/m.py') HANDLER = 'm.run'",
        "CREATE PROCEDURE",
        "procedure needs PACKAGES with snowflake-snowpark-python",
    ),
    (
        "CREATE FUNCTION META.f(d NUMBER) RETURNS VARCHAR LANGUAGE PYTHON "
        "RUNTIME_VERSION = '3.12' HANDLER = 'm.run'",
        "CREATE FUNCTION",
        "routine needs IMPORTS of one stage file ending in .py",
    ),
]


@pytest.mark.parametrize("statement, kind, message", BAD)
def test_bad_statement_has_exact_finding(
    statement: str, kind: str, message: str
) -> None:
    assert check_statement(statement) == [(kind, message)]


def test_unknown_command_is_not_passed_silently() -> None:
    findings = check_statement("CREATE ALERT a SCHEDULE = '1 minute' AS SELECT 1")
    assert findings == [
        ("CREATE", "generic command in sqlglot and no rule covers this kind")
    ]


START_MSG = "statement does not start with a known keyword"


def test_stray_text_after_a_semicolon_is_a_finding() -> None:
    findings = check_text("COPY INTO t FROM @s/path;x;", "f.sql")
    assert [(f.statement_no, f.kind, f.message) for f in findings] == [
        (2, "X", START_MSG)
    ]


@pytest.mark.parametrize(
    "statement, kind",
    [
        ("x", "X"),
        ("(SELECT 1)", "(SELECT"),
        ("INTO t FROM @s", "INTO"),
        ("FROM t", "FROM"),
        ("1", "1"),
        ("/* c */ stray words here", "STRAY"),
    ],
)
def test_a_statement_must_start_with_a_known_keyword(statement: str, kind: str) -> None:
    assert check_statement(statement) == [(kind, START_MSG)]


@pytest.mark.parametrize("word", sorted(KNOWN_START))
def test_every_known_keyword_passes_the_start_rule(word: str) -> None:
    findings = check_statement(f"{word.lower()} x")
    assert (word, START_MSG) not in findings
    assert all(m != START_MSG for _, m in findings)


def test_the_start_rule_runs_before_every_other_rule() -> None:
    findings = check_statement("stray CREATE WAREHOUSE w AUTO_SUSPEND = 0")
    assert findings == [("STRAY", START_MSG)]


def test_parse_error_is_a_finding() -> None:
    findings = check_statement("SELECT FROM WHERE")
    assert len(findings) == 1
    assert findings[0][0] == "SELECT"
    assert findings[0][1].startswith("parse error: ")


def test_kind_of() -> None:
    assert (
        kind_of("-- c\ncreate or replace transient table x (a int)") == "CREATE TABLE"
    )
    assert kind_of("CREATE SECURE VIEW v AS SELECT 1") == "CREATE VIEW"
    assert kind_of("grant usage on schema a to role b") == "GRANT"
    assert kind_of("") == ""


# sqlglot results
SQLGLOT_RESULT = {
    "stream": "command",
    "task": "command",
    "dynamic_table": "parsed",
    "masking": "command",
    "pipe": "command",
    "resource_monitor": "command",
    "role": "command",
    "alter_task": "command",
    "alter_mask": "command",
    "alter_rap": "command",
    "warehouse": "parsed",
    "table": "parsed",
    "grant": "parsed",
    "procedure": "parsed",
    "function": "parsed",
}


def sqlglot_result(statement: str) -> str:
    try:
        tree = sqlglot.parse_one(statement, read="snowflake")
    except SqlglotError:
        return "error"
    return "command" if isinstance(tree, exp.Command) else "parsed"


@pytest.mark.parametrize("name", sorted(SQLGLOT_RESULT))
def test_sqlglot_result_by_kind(name: str) -> None:
    sample = GOOD["task_root" if name == "task" else name]
    assert sqlglot_result(sample) == SQLGLOT_RESULT[name]


@pytest.mark.parametrize(
    "statement, expected",
    [
        ("GRANT USAGE ON WAREHOUSE W TO ROLE r", "parsed"),
        ("GRANT ROLE a TO ROLE b", "command"),
        ("GRANT SELECT ON ALL TABLES IN SCHEMA D.RAW TO ROLE r", "command"),
        ("GRANT SELECT ON FUTURE TABLES IN SCHEMA D.RAW TO ROLE r", "command"),
    ],
)
def test_sqlglot_result_for_grant_forms(statement: str, expected: str) -> None:
    assert sqlglot_result(statement) == expected
    assert check_statement(statement) == []


def test_sqlglot_cannot_parse_row_access_policy() -> None:
    assert sqlglot_result(GOOD["row_access"]) == "error"


def test_check_text_numbers_statements_from_one() -> None:
    text = "SELECT 1; CREATE STREAM RAW.s; SELECT 2"
    findings = check_text(text, "f.sql")
    assert [(f.file, f.statement_no, f.kind) for f in findings] == [
        ("f.sql", 2, "CREATE STREAM")
    ]


def test_check_file_good(tmp_path: Path) -> None:
    path = tmp_path / "a.sql"
    path.write_text("CREATE SCHEMA IF NOT EXISTS RAW;\n", encoding="utf-8")
    assert check_file(path) == []


def test_check_file_missing(tmp_path: Path) -> None:
    findings = check_file(tmp_path / "none.sql")
    assert len(findings) == 1
    assert findings[0].message.startswith("cannot read file: ")


def test_check_file_link(tmp_path: Path) -> None:
    real = tmp_path / "a.sql"
    real.write_text("CREATE SCHEMA IF NOT EXISTS RAW;\n", encoding="utf-8")
    (tmp_path / "link.sql").symlink_to(real)
    assert check_file(tmp_path / "link.sql")[0].message == "not a regular file"


def test_check_file_directory(tmp_path: Path) -> None:
    folder = tmp_path / "d.sql"
    folder.mkdir()
    assert check_file(folder)[0].message == "not a regular file"


def test_check_file_symlink(tmp_path: Path) -> None:
    target = tmp_path / "real.sql"
    target.write_text("SELECT 1", encoding="utf-8")
    link = tmp_path / "link.sql"
    os.symlink(target, link)
    assert check_file(link)[0].message == "not a regular file"


def test_check_file_not_utf8(tmp_path: Path) -> None:
    path = tmp_path / "a.sql"
    path.write_bytes(b"SELECT '\xff'")
    assert check_file(path)[0].message == "file is not valid UTF-8"


def test_check_file_size_limit(tmp_path: Path) -> None:
    ok = tmp_path / "ok.sql"
    ok.write_bytes(b"SELECT 1;" + b" " * (MAX_FILE_BYTES - 9))
    assert check_file(ok) == []
    big = tmp_path / "big.sql"
    big.write_bytes(b"SELECT 1;" + b" " * (MAX_FILE_BYTES - 8))
    assert check_file(big)[0].message == f"file is larger than {MAX_FILE_BYTES} bytes"


def test_check_file_unreadable(tmp_path: Path) -> None:
    path = tmp_path / "a.sql"
    path.write_text("SELECT 1", encoding="utf-8")
    path.chmod(0)
    try:
        findings = check_file(path)
    finally:
        path.chmod(0o600)
    if os.geteuid() != 0:
        assert findings[0].message.startswith("cannot read file: ")


def test_main_ok(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "a.sql").write_text("SELECT 1", encoding="utf-8")
    assert main([str(tmp_path)]) == 0
    assert capsys.readouterr().out == "sql text check ok: 1 file(s)\n"


def test_main_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "a.sql"
    path.write_text("CREATE STREAM RAW.s", encoding="utf-8")
    assert main([str(path)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == (
        f"{path}:1: CREATE STREAM: stream has no source object (expected ON TABLE name)"
    )
    assert out[1] == "1 finding(s) in 1 file(s)"


def test_main_no_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path)]) == 1
    assert capsys.readouterr().out == "no sql files found\n"


def test_main_escapes_file_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "a\nb.sql"
    path.write_text("CREATE STREAM RAW.s", encoding="utf-8")
    assert main([str(path)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert "a\\nb.sql" in out[0]
    assert len(out) == 2
