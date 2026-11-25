import json
import math
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

MAX_ROWS = 50
MAX_CELL = 200
MAX_ERROR = 500
BIG_INT = 10**18
FILE_NAMES = ("results.json", "warehouse_usage.json", "screenshots.md")
NOTICE = (
    "Synthetic data only. All rights reserved by Mehmet Tuzunkan. Commercial use "
    "needs a paid license: https://www.linkedin.com/in/mstuzunkan . Decision "
    "support only. Not legal, tax, accounting or assurance advice. No guarantee "
    "of compliance."
)
SCREENSHOTS = (
    "Snowsight query history for the run warehouse, with the COPY and MERGE queries",
    "The task graph of the root task and the merge task",
    "The refresh history of the dynamic table",
    "The policy attachment page of the masked table",
    "The resource monitor, with its triggers",
    "The cloned database in the database list",
    "The warehouse page, with auto-suspend set to 60 seconds",
)


class EvidenceError(ValueError):
    pass


def clean(text: object, limit: int = MAX_ERROR) -> str:
    raw = str(text).encode("unicode_escape").decode("ascii")
    return raw[:limit]


def cell(value: object) -> str | int | float | bool | None:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int) and abs(value) < BIG_INT:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return clean(value, MAX_CELL)


@dataclass(frozen=True)
class StatementResult:
    sql: str
    row_count: int
    rows: tuple[tuple[object, ...], ...] = ()


@dataclass(frozen=True)
class StepResult:
    name: str
    role: str
    status: str
    statements: tuple[StatementResult, ...] = ()
    error: str | None = None
    elapsed_seconds: float = 0.0


class Scrubber:
    def __init__(self, replacements: Mapping[str, str | Sequence[str]]) -> None:
        pairs: list[tuple[str, str]] = []
        for label, found in replacements.items():
            for value in [found] if isinstance(found, str) else found:
                if not value:
                    continue
                pairs.append((value, label))
                escaped = value.encode("unicode_escape").decode("ascii")
                if escaped != value:
                    pairs.append((escaped, label))
        pairs.sort(key=lambda pair: len(pair[0]), reverse=True)
        self.patterns: list[tuple[re.Pattern[str], str]] = []
        for value, label in pairs:
            body = re.escape(value)
            if len(value) < 4:
                body = rf"(?<![A-Za-z0-9_]){body}(?![A-Za-z0-9_])"
            self.patterns.append((re.compile(body, re.IGNORECASE), label))

    def text(self, value: str) -> str:
        for pattern, label in self.patterns:
            value = pattern.sub(label, value)
        return value

    def leaks(self, value: str) -> bool:
        return any(p.search(value) for p, _ in self.patterns)

    def data(self, value: object) -> object:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {self.text(str(k)): self.data(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.data(v) for v in value]
        return value


def _statement(item: StatementResult) -> dict[str, object]:
    return {
        "sql": item.sql,
        "row_count": item.row_count,
        "rows": [[cell(c) for c in row] for row in item.rows[:MAX_ROWS]],
    }


def _step(step: StepResult) -> dict[str, object]:
    return {
        "name": step.name,
        "role": step.role,
        "status": step.status,
        "elapsed_seconds": round(step.elapsed_seconds, 3),
        "error": None if step.error is None else clean(step.error),
        "statements": [_statement(s) for s in step.statements],
    }


def render_json(data: object, scrub: Scrubber) -> str:
    text = json.dumps(scrub.data(data), indent=2, allow_nan=False) + "\n"
    if scrub.leaks(text):
        raise EvidenceError("evidence still holds a private value after scrubbing")
    return text


def results_text(
    steps: Sequence[StepResult],
    token: str,
    started: datetime,
    expected: Mapping[str, int],
    scrub: Scrubber,
) -> str:
    data = {
        "notice": NOTICE,
        "token": token,
        "started_utc": started.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expected_journal_lines": dict(expected),
        "steps": [_step(s) for s in steps],
    }
    return render_json(data, scrub)


def screenshots_text() -> str:
    lines = ["# Screenshots to take by hand", "", NOTICE, ""]
    lines += [f"{n}. {item}" for n, item in enumerate(SCREENSHOTS, start=1)]
    return "\n".join(lines) + "\n"


def stamp_name(stamp: datetime) -> str:
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise EvidenceError("evidence time must be timezone aware")
    return stamp.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _plain_dir(path: Path, label: str) -> None:
    try:
        info = path.lstat()
    except OSError as err:
        raise EvidenceError(f"cannot read {label}: {err.strerror}") from err
    if not stat.S_ISDIR(info.st_mode):
        raise EvidenceError(f"{label} is not a plain folder")


def write_evidence(base: Path, stamp: datetime, files: Mapping[str, str]) -> Path:
    if set(files) != set(FILE_NAMES):
        raise EvidenceError("evidence needs exactly the three known files")
    name = stamp_name(stamp)
    _plain_dir(base.parent, "evidence parent")
    if not os.path.lexists(base):
        base.mkdir()
    _plain_dir(base, "evidence folder")
    final = base / name
    if os.path.lexists(final):
        raise EvidenceError(f"evidence folder already exists: {name}")
    work = base / f".tmp-{name}"
    work.mkdir()
    made: list[Path] = []
    try:
        for file_name in FILE_NAMES:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(work / file_name, flags, 0o600)
            made.append(work / file_name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(files[file_name])
        os.rename(work, final)
    except BaseException:
        for path in made:
            path.unlink(missing_ok=True)
        work.rmdir()
        raise
    return final
