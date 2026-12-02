from importlib.metadata import metadata

NAMES = [
    "duckdb",
    "sqlglot",
    "pytest",
    "pytest-cov",
    "pytest-xdist",
    "hypothesis",
    "pyarrow",
    "snowflake-snowpark-python",
    "snowflake-connector-python",
    "pandas",
    "numpy",
    "ruff",
    "mypy",
    "hatchling",
    "packaging",
    "pathspec",
    "pluggy",
    "tomlkit",
    "trove-classifiers",
]

for name in NAMES:
    info = metadata(name)
    found = info.get("License-Expression") or info.get("License")
    if not found:
        found = "; ".join(
            c for c in info.get_all("Classifier") or [] if c.startswith("License")
        )
    print(name, info["Version"], found or "unknown")
