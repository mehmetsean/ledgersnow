# Third-party notices

Runtime dependencies: duckdb (pinned 2.0.1) and sqlglot (pinned 30.35.0). Dev tools: pytest, pytest-cov, pytest-xdist, hypothesis, pyarrow, snowflake-snowpark-python, ruff, mypy, hatchling. Optional extra `proof`: snowflake-connector-python (pinned 4.8.1). The build tool hatchling (1.33.0) builds the package, and is also a dev tool because `tests/test_wheel.py` builds a wheel with it. Each keeps its own license. Licenses as listed in the installed package metadata (check: `python scripts/list_licenses.py`):

- duckdb 2.0.1: MIT (metadata gives the license as a classifier)
- sqlglot 30.35.0: MIT
- pytest 9.2.0: MIT
- pytest-cov 7.1.0: MIT
- pytest-xdist 3.8.0: MIT
- hypothesis 6.170.17: MPL-2.0
- pyarrow 26.0.1: Apache-2.0 (writes the Parquet test files that synthbiz produces)
- snowflake-snowpark-python 1.58.0: Apache License, Version 2.0 (installed with the `localtest` extra, which also installs pandas, numpy and other packages that this repo does not pin)
- snowflake-connector-python 4.8.1: Apache-2.0 (the optional `proof` extra, imported only by the proof script when it runs against an account, and also installed by the Snowpark package)
- pandas, not pinned here, installed by that extra: BSD-3-Clause
- numpy, not pinned here, installed by that extra: BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0
- ruff 0.17.6: MIT
- mypy 2.4.1: MIT
- hatchling 1.33.0: MIT
- packaging, not pinned here, installed by hatchling: Apache-2.0 OR BSD-2-Clause
- pathspec, not pinned here, installed by hatchling: MPL-2.0 (metadata gives the license as a classifier)
- pluggy, not pinned here, installed by hatchling: MIT
- tomlkit, not pinned here, installed by hatchling: MIT
- trove-classifiers, not pinned here, installed by hatchling: Apache-2.0 (metadata gives the license as a classifier)

hatchling is also the build backend. Its license is MIT. Check: `gh api repos/pypa/hatch/license --jq .license.spdx_id`.

Snowflake documentation: the settings, credit rates and statement forms in this repo were read from docs.snowflake.com pages (URLs and read dates are in docs/cost.md, credits.toml and docs/spec.md). No Snowflake text or code is copied. Snowflake is a trademark of Snowflake Inc., and this repo is not affiliated with it.

The `:root` color and spacing token block in `demo/report.py` is copied from the synthbiz demo stylesheet (same owner, all rights reserved).

synthbiz, pinned to commit 5ce1ee1 (tag v0.3.0, own repo, all rights reserved), is a runtime dependency that supplies the table and column names, and generates the input data in tests.
