import pytest

from ledgersnow.sqlcheck import check_task_graph, check_text, ddl_body

ROOT = (
    "CREATE TASK META.root SCHEDULE = '1 MINUTE' "
    "WHEN SYSTEM$STREAM_HAS_DATA('RAW.S') AS SELECT 1"
)
CHILD = "CREATE TASK META.child AFTER META.root AS SELECT 2"
GRAND = "CREATE TASK META.grand AFTER META.child AS SELECT 3"
RESUMES = [
    "ALTER TASK META.grand RESUME",
    "ALTER TASK META.child RESUME",
    "ALTER TASK META.root RESUME",
]


def test_good_graph_has_no_findings() -> None:
    assert check_task_graph([ROOT, CHILD, GRAND, *RESUMES]) == []


def test_statements_that_are_not_tasks_are_ignored() -> None:
    assert check_task_graph(["SELECT 1", "ALTER TASK META.x SUSPEND"]) == []


def test_a_diamond_graph_is_fine() -> None:
    left = "CREATE TASK META.left AFTER META.root AS SELECT 1"
    right = "CREATE TASK META.right AFTER META.root AS SELECT 1"
    join = "CREATE TASK META.join AFTER META.left, META.right AS SELECT 1"
    resumes = [f"ALTER TASK META.{n} RESUME" for n in ["join", "left", "right", "root"]]
    assert check_task_graph([ROOT, left, right, join, *resumes]) == []


def test_unknown_predecessor() -> None:
    found = check_task_graph([ROOT, "CREATE TASK META.c AFTER META.nope AS SELECT 1"])
    assert "task META.C runs after META.NOPE, which is not created" in found


def test_cycle() -> None:
    a = "CREATE TASK META.a AFTER META.b AS SELECT 1"
    b = "CREATE TASK META.b AFTER META.a AS SELECT 1"
    found = check_task_graph(
        [a, b, "ALTER TASK META.a RESUME", "ALTER TASK META.b RESUME"]
    )
    assert "task graph has a cycle through META.A, META.B" in found


def test_two_roots_in_one_graph() -> None:
    other = "CREATE TASK META.other SCHEDULE = '5 MINUTE' AS SELECT 1"
    both = "CREATE TASK META.both AFTER META.root, META.other AS SELECT 1"
    resumes = [f"ALTER TASK META.{n} RESUME" for n in ["both", "other", "root"]]
    found = check_task_graph([ROOT, other, both, *resumes])
    assert "one task graph has several root tasks: META.OTHER, META.ROOT" in found


def test_two_separate_graphs_are_fine() -> None:
    other = "CREATE TASK META.other SCHEDULE = '5 MINUTE' AS SELECT 1"
    resumes = ["ALTER TASK META.root RESUME", "ALTER TASK META.other RESUME"]
    assert check_task_graph([ROOT, other, *resumes]) == []


def test_task_created_twice() -> None:
    found = check_task_graph([ROOT, ROOT, "ALTER TASK META.root RESUME"])
    assert found == ["task META.ROOT is created twice"]


def test_task_never_resumed() -> None:
    found = check_task_graph([ROOT, CHILD, "ALTER TASK META.root RESUME"])
    assert found == ["task META.CHILD is never resumed (tasks are created suspended)"]


def test_root_resumed_before_child() -> None:
    found = check_task_graph(
        [ROOT, CHILD, "ALTER TASK META.root RESUME", "ALTER TASK META.child RESUME"]
    )
    assert found == ["task META.ROOT is resumed before its child META.CHILD"]


def test_graph_size_limit() -> None:
    chain = ["CREATE TASK T0 SCHEDULE = '1 MINUTE' AS SELECT 1"]
    for n in range(1, 1001):
        chain.append(f"CREATE TASK T{n} AFTER T{n - 1} AS SELECT 1")
    resumes = [f"ALTER TASK T{n} RESUME" for n in range(1000, -1, -1)]
    assert check_task_graph(chain[:1000] + resumes[1:]) == []
    found = check_task_graph(chain + resumes)
    assert found == ["task graph has more than 1000 tasks"]


def test_more_than_100_children() -> None:
    kids = [f"CREATE TASK K{n} AFTER META.root AS SELECT 1" for n in range(101)]
    resumes = [f"ALTER TASK K{n} RESUME" for n in range(101)]
    found = check_task_graph([ROOT, *kids, *resumes, "ALTER TASK META.root RESUME"])
    assert found == ["task META.ROOT has more than 100 child tasks"]


def test_more_than_100_predecessors() -> None:
    parents = [f"CREATE TASK P{n} AFTER META.root AS SELECT 1" for n in range(101)]
    names = ", ".join(f"P{n}" for n in range(101))
    last = f"CREATE TASK LAST AFTER {names} AS SELECT 1"
    resumes = ["ALTER TASK LAST RESUME"]
    resumes += [f"ALTER TASK P{n} RESUME" for n in range(101)]
    found = check_task_graph(
        [ROOT, *parents, last, *resumes, "ALTER TASK META.root RESUME"]
    )
    assert found == [
        "task LAST has more than 100 predecessors",
        "task META.ROOT has more than 100 child tasks",
    ]


def test_check_text_reports_graph_findings_with_a_kind() -> None:
    text = ";\n".join([ROOT, CHILD]) + ";"
    findings = check_text(text, "graph.sql")
    kinds = {(f.kind, f.message) for f in findings}
    assert (
        "TASK GRAPH",
        "task META.ROOT is never resumed (tasks are created suspended)",
    ) in kinds


def test_task_body_that_does_not_parse_is_a_finding() -> None:
    text = "CREATE TASK META.root SCHEDULE = '1 MINUTE' WHEN TRUE AS MERGE INTO INTO;"
    findings = check_text(text + "ALTER TASK META.root RESUME;")
    assert [f.kind for f in findings] == ["CREATE TASK"]
    assert findings[0].message.startswith("task body does not parse")


def test_task_body_merge_with_qualify_parses() -> None:
    text = (
        "CREATE TASK META.root SCHEDULE = '1 MINUTE' WHEN TRUE AS "
        "MERGE INTO A AS t USING (SELECT k FROM B QUALIFY ROW_NUMBER() OVER "
        "(PARTITION BY k ORDER BY k) = 1) AS s ON t.k = s.k "
        "WHEN NOT MATCHED THEN INSERT (k) VALUES (s.k);"
        "ALTER TASK META.root RESUME;"
    )
    assert check_text(text) == []


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("CREATE TASK t AS SELECT 1", "SELECT 1"),
        ("CREATE TASK t WHEN x = 'as' AS SELECT 'AS'", "SELECT 'AS'"),
        ("CREATE TASK t -- as\nAS\n  SELECT 1", "SELECT 1"),
        ("CREATE TASK t AS $$ SELECT 1 $$", "$$ SELECT 1 $$"),
        ("CREATE TASK t ASC", None),
        ("CREATE TASK t", None),
    ],
)
def test_ddl_body(statement: str, expected: str | None) -> None:
    assert ddl_body(statement) == expected
