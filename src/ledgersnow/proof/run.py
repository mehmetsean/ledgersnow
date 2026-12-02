import argparse
import importlib
import re
import signal
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any, Protocol

import ledgersnow.snow as snow_package
from ledgersnow.credits import CreditsError, load_rates, warehouse_credits
from ledgersnow.proof.evidence import (
    MAX_ROWS,
    NO_SCRUB,
    NOTICE,
    Scrubber,
    StatementResult,
    StepResult,
    check_evidence_dir,
    clean,
    render_json,
    results_text,
    screenshots_text,
    write_evidence,
)
from ledgersnow.proof.names import ProofNames, make_names, new_token
from ledgersnow.proof.plan import (
    ACCOUNT_ROLE,
    Step,
    build_steps,
    exists_statements,
    found_rows,
    preflight_statements,
    prepare_data,
    role_statements,
    teardown_statements,
    usage_statement,
)

ENV_REQUIRED = (
    "LEDGERSNOW_ACCOUNT",
    "LEDGERSNOW_USER",
    "LEDGERSNOW_ROLE",
    "LEDGERSNOW_REGION",
)
ENV_PASSWORD = "LEDGERSNOW_PASSWORD"
ENV_KEY_PATH = "LEDGERSNOW_PRIVATE_KEY_PATH"
ENV_PASSPHRASE = "LEDGERSNOW_PRIVATE_KEY_PASSPHRASE"
ACCOUNT_RE = re.compile(r"[A-Za-z0-9._-]{1,120}")
TEXT_RE = re.compile(r"[^\x00-\x1f\x7f]{1,255}")
SIZE = "XSMALL"
BASE_STEP = "database"
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
STATEMENT_TIMEOUT = 900
DRY_ACCOUNT = "<ACCOUNT>"
DRY_FOLDER = "<DATA_DIR>"
DRY_PACKAGE = "<PACKAGE_DIR>"
Row = tuple[object, ...]


class ProofError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    account: str
    user: str
    role: str
    region: str
    password: str | None = field(default=None, repr=False)
    key_path: str | None = field(default=None, repr=False)
    passphrase: str | None = field(default=None, repr=False)


class Runner(Protocol):
    def run(self, sql: str) -> list[Row]: ...

    def close(self) -> None: ...


def read_config(env: Mapping[str, str]) -> Config:
    missing = [n for n in ENV_REQUIRED if not env.get(n, "").strip()]
    if missing:
        raise ProofError(f"missing environment variables: {', '.join(missing)}")
    password = env.get(ENV_PASSWORD, "").strip() or None
    key_path = env.get(ENV_KEY_PATH, "").strip() or None
    if (password is None) == (key_path is None):
        raise ProofError(f"set exactly one of {ENV_PASSWORD} and {ENV_KEY_PATH}")
    values = {n: env[n].strip() for n in ENV_REQUIRED}
    if ACCOUNT_RE.fullmatch(values["LEDGERSNOW_ACCOUNT"]) is None:
        raise ProofError("LEDGERSNOW_ACCOUNT has characters that are not allowed")
    for name in ("LEDGERSNOW_USER", "LEDGERSNOW_REGION"):
        if TEXT_RE.fullmatch(values[name]) is None:
            raise ProofError(f"{name} is too long or has control characters")
    for name, found in ((ENV_PASSWORD, password), (ENV_KEY_PATH, key_path)):
        if found is not None and TEXT_RE.fullmatch(found) is None:
            raise ProofError(f"{name} has control characters")
    role = values["LEDGERSNOW_ROLE"].upper()
    if role != ACCOUNT_ROLE:
        raise ProofError(
            f"LEDGERSNOW_ROLE must be {ACCOUNT_ROLE}, the resource monitor "
            "step needs it"
        )
    passphrase = env.get(ENV_PASSPHRASE, "").strip() or None
    if passphrase is not None and key_path is None:
        raise ProofError(f"{ENV_PASSPHRASE} needs {ENV_KEY_PATH}")
    return Config(
        values["LEDGERSNOW_ACCOUNT"],
        values["LEDGERSNOW_USER"],
        role,
        values["LEDGERSNOW_REGION"],
        password,
        key_path,
        passphrase,
    )


class SnowRunner:
    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def run(self, sql: str) -> list[Row]:
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql)
            return [tuple(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def close(self) -> None:
        self.connection.close()


def connect_real(config: Config) -> Runner:
    connector = importlib.import_module("snowflake.connector")
    settings: dict[str, Any] = {
        "account": config.account,
        "user": config.user,
        "role": config.role,
        "login_timeout": 60,
        "session_parameters": {
            "QUERY_TAG": "ledgersnow-proof",
            "STATEMENT_TIMEOUT_IN_SECONDS": STATEMENT_TIMEOUT,
        },
    }
    if config.key_path is not None:
        settings["authenticator"] = "SNOWFLAKE_JWT"
        settings["private_key_file"] = config.key_path
        if config.passphrase is not None:
            settings["private_key_file_pwd"] = config.passphrase
    else:
        settings["password"] = config.password
    return SnowRunner(connector.connect(**settings))


def send(
    runner: Runner, sql: str, done: list[StatementResult], keep: bool = False
) -> None:
    try:
        rows = runner.run(sql)
    except Exception:
        done.append(StatementResult(sql, 0))
        raise
    done.append(StatementResult(sql, len(rows), tuple(rows[:MAX_ROWS]) if keep else ()))


def use_role(runner: Runner, role: str, done: list[StatementResult]) -> None:
    for sql in role_statements(role):
        send(runner, sql, done)


def run_step(runner: Runner, step: Step) -> StepResult:
    started = time.monotonic()
    done: list[StatementResult] = []
    try:
        use_role(runner, step.role, done)
        for sql in step.statements:
            send(runner, sql, done, keep=True)
    except Exception as err:
        text = f"{type(err).__name__}: {err}"
        spent = time.monotonic() - started
        return StepResult(step.name, step.role, "error", tuple(done), text, spent)
    return StepResult(
        step.name, step.role, "ok", tuple(done), None, time.monotonic() - started
    )


def execute_plan(
    runner: Runner, steps: Sequence[Step], results: list[StepResult]
) -> None:
    failed: set[str] = set()
    for step in steps:
        waits = bool(step.when_failed) and step.when_failed not in failed
        no_base = BASE_STEP in failed and step.name != BASE_STEP
        if waits or no_base:
            results.append(StepResult(step.name, step.role, "skipped"))
            print(f"step {step.name}: skipped")
            continue
        result = run_step(runner, step)
        results.append(result)
        if result.status == "error":
            failed.add(step.name)
        print(f"step {step.name}: {result.status}")


def preflight(runner: Runner, names: ProofNames, scrub: Scrubber) -> list[str]:
    first, *shows = preflight_statements(names)
    rows = runner.run(first)
    role = str(rows[0][0]).upper() if rows and rows[0] else ""
    problems = []
    if role != ACCOUNT_ROLE:
        problems.append(f"current role is {clean(role, scrub, 40)}, not {ACCOUNT_ROLE}")
    for sql in shows:
        if found_rows(names, runner.run(sql)):
            problems.append(f"a proof name already exists: {sql}")
    return problems


def teardown(
    runner: Runner, names: ProofNames, scrub: Scrubber
) -> tuple[StepResult, list[str]]:
    started = time.monotonic()
    done: list[StatementResult] = []
    errors: list[str] = []
    try:
        use_role(runner, ACCOUNT_ROLE, done)
    except Exception as err:
        errors.append(f"{type(err).__name__}: {err}")
    for _, sql in teardown_statements(names):
        try:
            send(runner, sql, done)
        except Exception as err:
            errors.append(f"{type(err).__name__}: {err}")
    left: list[str] = []
    for sql in exists_statements(names):
        try:
            rows = runner.run(sql)
        except Exception as err:
            done.append(StatementResult(sql, 0))
            errors.append(f"{type(err).__name__}: {err}")
            left.append(f"cannot check {sql}")
            continue
        done.append(StatementResult(sql, len(rows), tuple(rows[:MAX_ROWS])))
        for row in found_rows(names, rows):
            left.append(f"{sql}: {clean(row[:2], scrub, 80)}")
    status = "ok" if not errors and not left else "error"
    text = clean("; ".join(errors), scrub) if errors else None
    spent = time.monotonic() - started
    return StepResult("teardown", ACCOUNT_ROLE, status, tuple(done), text, spent), left


def read_usage(
    runner: Runner,
    names: ProofNames,
    results: Sequence[StepResult],
    scrub: Scrubber,
) -> dict[str, object]:
    seconds = sum(r.elapsed_seconds for r in results)
    out: dict[str, object] = {"notice": NOTICE, "run_seconds": round(seconds, 1)}
    try:
        rates, minimum = load_rates()
        guess = warehouse_credits(SIZE, int(seconds), rates, minimum)
        out["estimated_credits"] = round(guess, 4)
        out["estimate_note"] = (
            f"An estimate, not an upper bound and not billing data: {SIZE} "
            "running for the summed step time of the run, with the 60 second "
            "minimum applied once, from credits.toml. It leaves out the time "
            "between steps and the auto-suspend wait. Snowflake bills the minimum "
            "each time the warehouse starts, so the billed credits can be higher. "
            "Serverless task credits (tasks with no warehouse) are outside the "
            "monitor and outside this estimate."
        )
    except CreditsError as err:
        out["estimated_credits"] = None
        out["estimate_note"] = f"not computed: {clean(err, scrub)}"
    try:
        use_role(runner, ACCOUNT_ROLE, [])
        rows = runner.run(usage_statement(names))
        used, seen = rows[0] if rows else (None, 0)
        out["account_usage_credits"] = None if used is None else str(used)
        out["account_usage_rows"] = seen
        out["account_usage_note"] = (
            "from SNOWFLAKE.ACCOUNT_USAGE; this view can lag behind the run, so "
            "an empty result right after the run is expected"
        )
    except Exception as err:
        out["account_usage_credits"] = None
        out["account_usage_rows"] = 0
        out["account_usage_note"] = f"not readable: {clean(err, scrub)}"
    return out


def render_plan(names: ProofNames, steps: Sequence[Step]) -> list[str]:
    lines = ["-- ledgersnow proof dry run: nothing is sent anywhere"]
    lines.append(f"-- token {names.token}")
    lines.append("-- preflight (ACCOUNTADMIN)")
    lines += [f"{sql};" for sql in preflight_statements(names)]
    for step in steps:
        note = f", only if {step.when_failed} failed" if step.when_failed else ""
        lines.append(f"-- step {step.name} (role {step.role}{note})")
        lines += [f"{sql};" for sql in role_statements(step.role)]
        lines += [f"{sql};" for sql in step.statements]
    lines.append("-- usage (ACCOUNTADMIN)")
    lines += [f"{sql};" for sql in role_statements(ACCOUNT_ROLE)]
    lines.append(f"{usage_statement(names)};")
    lines.append("-- teardown (ACCOUNTADMIN, runs in a finally block)")
    lines += [f"{sql};" for sql in role_statements(ACCOUNT_ROLE)]
    lines += [f"{sql};" for _, sql in teardown_statements(names)]
    lines += [f"{sql};" for sql in exists_statements(names)]
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ledgersnow.proof.run")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--no-parquet", action="store_true")
    parser.add_argument("--token", default=None)
    parser.add_argument("--evidence-dir", default=None)
    return parser


def parse(argv: Sequence[str]) -> argparse.Namespace:
    return build_parser().parse_args(list(argv))


def check_flags(args: argparse.Namespace) -> None:
    if args.dry_run and (args.yes or args.evidence_dir is not None):
        raise ProofError("--dry-run cannot be combined with --yes or --evidence-dir")
    if args.token is not None and not args.dry_run:
        raise ProofError("--token is only for --dry-run")


def dry_run(args: argparse.Namespace) -> int:
    names = make_names(args.token or new_token())
    with tempfile.TemporaryDirectory(prefix="ledgersnow-dry-") as work:
        data = prepare_data(Path(work), parquet=not args.no_parquet, folder=DRY_FOLDER)
    steps = build_steps(names, data, DRY_PACKAGE)
    for line in render_plan(names, steps):
        print(line)
    return 0


def package_folder() -> str:
    found = getattr(snow_package, "__file__", None)
    if not found:
        raise ProofError("cannot find the ledgersnow.snow folder")
    return str(Path(found).resolve().parent)


def scrubber(config: Config, folders: Mapping[str, str]) -> Scrubber:
    labels: dict[str, str | Sequence[str]] = {
        "<ACCOUNT>": [config.account, config.account.split(".")[0]],
        "<USER>": config.user,
        "<REGION>": config.region,
        "<SECRET>": config.password or config.passphrase or "",
        "<KEY_PATH>": config.key_path or "",
        "<HOME>": str(Path.home()),
    }
    labels.update(folders)
    return Scrubber(labels)


@contextmanager
def stop_as_interrupt() -> Iterator[None]:
    old = {number: signal.getsignal(number) for number in STOP_SIGNALS}
    installed = True

    def stop(signum: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    try:
        for number in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, stop)
    except ValueError:
        installed = False
    try:
        yield
    finally:
        if installed:
            for number, handler in old.items():
                signal.signal(number, handler or signal.SIG_DFL)


def hold_signals() -> None:
    try:
        for number in STOP_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
    except ValueError:
        pass


def close_quietly(runner: Runner) -> None:
    try:
        runner.close()
    except Exception:
        pass


def save(
    base: Path,
    started: datetime,
    names: ProofNames,
    results: Sequence[StepResult],
    usage: Mapping[str, object],
    expected: Mapping[str, int],
    scrub: Scrubber,
    left: Sequence[str],
    interrupted: bool,
) -> Path:
    files = {
        "results.json": results_text(
            results, names.token, started, expected, scrub, left, interrupted
        ),
        "warehouse_usage.json": render_json(usage, scrub),
        "screenshots.md": screenshots_text(),
    }
    return write_evidence(base, started, files)


def real_run(
    args: argparse.Namespace,
    env: Mapping[str, str],
    connect: Callable[[Config], Runner],
    now: Callable[[], datetime],
) -> int:
    config = read_config(env)
    scrub = scrubber(config, {})
    try:
        return proof(args, config, connect, now)
    except Exception as err:
        print(f"error: {type(err).__name__}: {clean(err, scrub)}", file=sys.stderr)
        return 1


def proof(
    args: argparse.Namespace,
    config: Config,
    connect: Callable[[Config], Runner],
    now: Callable[[], datetime],
) -> int:
    names = make_names(new_token())
    print("planned names, nothing exists yet:")
    for name in names.every_name():
        print(f"  {name}")
    if not args.yes:
        print("add --yes to run the proof against the account")
        return 1
    started = now()
    base = Path(args.evidence_dir or "evidence")
    check_evidence_dir(base, started)
    with tempfile.TemporaryDirectory(prefix="ledgersnow-proof-") as work:
        data = prepare_data(Path(work), parquet=not args.no_parquet)
        snow = package_folder()
        steps = build_steps(names, data, snow)
        scrub = scrubber(config, {"<DATA_DIR>": data.folder, "<PACKAGE_DIR>": snow})
        with stop_as_interrupt():
            runner = connect(config)
            try:
                problems = preflight(runner, names, scrub)
                if problems:
                    for problem in problems:
                        print(f"preflight: {problem}")
                    return 1
                return run_all(
                    runner,
                    names,
                    steps,
                    data.counts,
                    base,
                    started,
                    scrub,
                    lambda: connect(config),
                )
            finally:
                close_quietly(runner)


def second_teardown(
    reconnect: Callable[[], Runner],
    names: ProofNames,
    scrub: Scrubber,
    results: list[StepResult],
    closing: StepResult,
    left: list[str],
) -> tuple[StepResult, list[str]]:
    try:
        fresh = reconnect()
    except Exception as err:
        found = clean(f"{type(err).__name__}: {err}", scrub)
        return closing, [*left, f"could not reconnect: {found}"]
    try:
        again, now_left = teardown(fresh, names, scrub)
    finally:
        close_quietly(fresh)
    results.append(replace(again, name="teardown_retry"))
    return again, now_left


def show_left(names: ProofNames, left: Sequence[str], closing: StepResult) -> None:
    for item in left:
        print(f"left behind: {item}")
    if closing.status != "ok":
        print("drop by hand as ACCOUNTADMIN, in this order:")
        for _, sql in teardown_statements(names):
            print(f"  {sql};")


def save_quietly(
    base: Path,
    started: datetime,
    names: ProofNames,
    results: Sequence[StepResult],
    usage: Mapping[str, object],
    expected: Mapping[str, int],
    scrub: Scrubber,
    left: Sequence[str],
    interrupted: bool,
) -> bool:
    try:
        saved = save(
            base, started, names, results, usage, expected, scrub, left, interrupted
        )
    except Exception as err:
        print(f"evidence not written: {type(err).__name__}")
        return False
    print(f"evidence written to {clean(saved, scrub, 200)}")
    return True


def run_all(
    runner: Runner,
    names: ProofNames,
    steps: Sequence[Step],
    expected: Mapping[str, int],
    base: Path,
    started: datetime,
    scrub: Scrubber,
    reconnect: Callable[[], Runner],
) -> int:
    results: list[StepResult] = []
    usage: dict[str, object] = {"notice": NOTICE, "note": "the run did not finish"}
    left: list[str] = []
    interrupted = False
    closing = StepResult("teardown", ACCOUNT_ROLE, "error")
    try:
        try:
            execute_plan(runner, steps, results)
            usage = read_usage(runner, names, results, scrub)
        except KeyboardInterrupt:
            interrupted = True
            usage = {"notice": NOTICE, "note": "the run was interrupted"}
        finally:
            hold_signals()
            closing, left = teardown(runner, names, scrub)
            results.append(closing)
            if closing.status != "ok":
                closing, left = second_teardown(
                    reconnect, names, scrub, results, closing, left
                )
    finally:
        show_left(names, left, closing)
        write_failed = not save_quietly(
            base, started, names, results, usage, expected, scrub, left, interrupted
        )
    counts = {s: sum(1 for r in results if r.status == s) for s in ("ok", "error")}
    print(f"steps ok: {counts['ok']}, steps with an error: {counts['error']}")
    print(f"teardown: {closing.status}")
    if closing.status != "ok":
        return 2
    if interrupted:
        print("the run was interrupted")
        return 130
    if write_failed:
        return 1
    return 0


def main(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[Config], Runner] = connect_real,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    try:
        args = parse(argv)
    except SystemExit as err:
        return 1 if err.code else 0
    try:
        check_flags(args)
        if args.dry_run:
            return dry_run(args)
        return real_run(args, {} if env is None else env, connect, now)
    except Exception as err:
        print(f"error: {type(err).__name__}: {clean(err, NO_SCRUB)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    import os

    sys.exit(main(sys.argv[1:], env=os.environ))
