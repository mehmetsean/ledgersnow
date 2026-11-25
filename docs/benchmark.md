# Benchmark: full rebuild against incremental merge

This benchmark runs on the DuckDB fake, not on Snowflake. It compares two ways to bring `CORE.journal_lines` and the trial balance up to date after one new monthly batch arrives, and it checks that both give the same tables. It does not show Snowflake credits, micro-partition behavior, warehouse start time, or the cost of the stream and task machinery. The stream here is a Python offset. The numbers are one machine, one day, and small data (at most about 31 thousand rows).

Baseline: delete all rows of `CORE.journal_lines`, reset the stream, merge every row of `RAW` and rebuild the trial balance snapshot. Candidate: merge only the new batch and refresh the snapshot for its period. Before any number is printed the script compares an md5 of the sorted rows of `CORE.journal_lines` and of the snapshot for every run, and it stops with an error if they differ. Input: synthbiz seed 42, `--anomaly-rate` default. Each run starts from a fresh copy of a prepared database file, so every run sees the same state.

Machine: Darwin 27.2.0 arm64, Python 3.12.13, DuckDB 2.0.1, 10 logical CPUs. Median of 5 runs.

Commands, from the repo folder after `make setup`:

```
.venv/bin/python benchmarks/run.py
.venv/bin/python benchmarks/run.py --quick
```

The second command checks equality only and prints no timings. It runs inside the test suite too.

| size | months | rows in RAW | new batch rows | incremental ms | full ms | time ratio | rows read ratio | rows written ratio |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| small | 12 | 1440 | 126 | 18.4 | 22.6 | 1.2 | 11.4 | 11.5 |
| small | 36 | 4412 | 118 | 20.3 | 33.8 | 1.7 | 37.4 | 37.2 |
| medium | 12 | 3618 | 338 | 19.5 | 23.8 | 1.2 | 10.7 | 10.7 |
| medium | 36 | 11158 | 308 | 18.7 | 47.9 | 2.6 | 36.2 | 36.2 |
| large | 12 | 9932 | 886 | 20.6 | 41.4 | 2.0 | 11.2 | 11.2 |
| large | 36 | 30748 | 852 | 24.6 | 191.5 | 7.8 | 36.1 | 36.1 |

Reading the table:

- The headline is the time ratio for medium, 12 months: 1.2 (DuckDB, this machine). The row ratio next to it is 10.7.
- The row ratios follow the data size: the new batch is one month, so the rows read fall by about the number of months. The time ratio is far smaller at 12 months, because a fixed cost (a transaction, a stream table, a view) takes most of the 20 ms. The gap grows with the data, to 7.8 for the large 36 month set.
- Rows read and written are counted from the tables after each run, not read from an engine counter. Rows written are the merged rows plus the trial balance rows of the changed periods.
- The incremental time grows a little with the data (18 to 25 ms from the smallest to the largest set), which fits a MERGE that still reads part of `CORE`. This was not profiled. The row ratios are a statement about the logic, and the time ratio is the measured result.
- Timings vary from run to run. Run the command to get your own numbers; the equality check is the part that must always pass.
