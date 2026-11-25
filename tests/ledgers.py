import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

from ledgersnow.fake_copy import FakeStage
from ledgersnow.fake_stream import FakeStream
from ledgersnow.migrate import apply, load_migrations
from ledgersnow.schema import TABLES
from ledgersnow.warehouse import Batch, build_mart, load_batch, merge_core

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime.fromtimestamp(1_764_000_000, tz=UTC)
HEADER = ",".join(TABLES["journal_lines"].columns) + "\n"

Line = tuple[str, str, str, int, int]


def line_row(line: Line) -> str:
    line_id, period, account, debit, credit = line
    return (
        f"{line_id},JE-{line_id},1,{period}-01,{period},{account},"
        f"{debit},{credit},memo,MANUAL,,USER_A,\n"
    )


def lines_csv(lines: Sequence[Line]) -> str:
    return HEADER + "".join(line_row(x) for x in lines)


class Ledger:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.conn = duckdb.connect()
        apply(self.conn, load_migrations(ROOT / "sql" / "migrations"))
        self.stage = FakeStage(folder / "stage")
        self.stream = FakeStream("RAW.journal_lines", True)
        self.ticks = 0

    def load(
        self,
        name: str,
        lines: Sequence[Line],
        *,
        merge: bool = True,
        force: bool = False,
        at: int | None = None,
    ) -> int:
        source = self.folder / "src" / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(lines_csv(lines), encoding="utf-8")
        self.ticks += 1
        minutes = self.ticks if at is None else at
        batch = Batch(
            "journal_lines",
            source,
            name,
            name,
            self.stage,
            T0 + timedelta(minutes=minutes),
            force,
        )
        load_batch(self.conn, batch)
        if not merge:
            return 0
        merged = merge_core(self.conn, self.stream)
        build_mart(self.conn)
        return merged

    def load_file(self, source: Path) -> int:
        self.ticks += 1
        batch = Batch(
            "journal_lines",
            source,
            source.name,
            source.name,
            self.stage,
            T0 + timedelta(minutes=self.ticks),
        )
        load_batch(self.conn, batch)
        merged = merge_core(self.conn, self.stream)
        build_mart(self.conn)
        return merged

    def core(self) -> list[tuple[str, str, str, int, int]]:
        rows = self.conn.execute(
            "SELECT line_id, period, account_id, debit_cents, credit_cents "
            "FROM CORE.journal_lines ORDER BY line_id"
        ).fetchall()
        return [(str(a), str(b), str(c), int(d), int(e)) for a, b, c, d, e in rows]

    def trial_balance(self) -> list[tuple[str, str, int, int, int]]:
        rows = self.conn.execute(
            "SELECT period, account_id, debit_cents, credit_cents, line_count "
            "FROM MART.trial_balance_snapshot ORDER BY 1, 2"
        ).fetchall()
        return [(str(a), str(b), int(c), int(d), int(e)) for a, b, c, d, e in rows]

    def view_trial_balance(self) -> list[tuple[str, str, int, int, int]]:
        rows = self.conn.execute(
            "SELECT period, account_id, debit_cents, credit_cents, line_count "
            "FROM MART.dt_trial_balance_monthly ORDER BY 1, 2"
        ).fetchall()
        return [(str(a), str(b), int(c), int(d), int(e)) for a, b, c, d, e in rows]

    def fact(self) -> list[tuple[str, int]]:
        rows = self.conn.execute(
            "SELECT line_id, net_cents FROM MART.fct_gl_line ORDER BY 1"
        ).fetchall()
        return [(str(a), int(b)) for a, b in rows]


@contextmanager
def ledger() -> Iterator[Ledger]:
    with tempfile.TemporaryDirectory() as name:
        env = Ledger(Path(name))
        try:
            yield env
        finally:
            env.conn.close()


def naive_trial_balance(
    lines: Sequence[Line],
) -> list[tuple[str, str, int, int, int]]:
    latest: dict[str, Line] = {}
    for line in lines:
        latest[line[0]] = line
    totals: dict[tuple[str, str], list[int]] = {}
    for _, period, account, debit, credit in latest.values():
        cell = totals.setdefault((period, account), [0, 0, 0])
        cell[0] += debit
        cell[1] += credit
        cell[2] += 1
    return [(p, a, v[0], v[1], v[2]) for (p, a), v in sorted(totals.items())]
