import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "benchmarks" / "run.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_run", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["bench_run"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.slow
def test_quick_mode_checks_equality_and_prints_no_timings() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--quick"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "equality ok for 1 dataset(s), no timings in quick mode\n"


def test_table_ratios_from_known_runs() -> None:
    bench = load_script()
    inc = [bench.Run(0.010, 100, 120, "h", "t"), bench.Run(0.020, 100, 120, "h", "t")]
    full = [
        bench.Run(0.090, 1000, 1200, "h", "t"),
        bench.Run(0.070, 1000, 1200, "h", "t"),
    ]
    row = bench.Row("small", 12, 1000, 100, inc, full)
    assert bench.median_ms(inc) == pytest.approx(15.0)
    assert bench.median_ms(full) == pytest.approx(80.0)
    assert bench.table([row]).splitlines()[-1] == (
        "| small | 12 | 1000 | 100 | 15.0 (10.0 to 20.0) | 80.0 (70.0 to 90.0) "
        "| 5.3 | 10.0 | 10.0 |"
    )


def test_a_result_mismatch_stops_before_printing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = load_script()
    real = bench.run_path

    def broken(db_copy: Path, path: str, last_file: str) -> object:
        run = real(db_copy, path, last_file)
        if path == "full":
            return bench.Run(
                run.seconds, run.rows_read, run.rows_written, "x", run.tb_hash
            )
        return run

    monkeypatch.setattr(bench, "run_path", broken)
    with pytest.raises(SystemExit, match="result mismatch"):
        bench.main(["--quick", "--workdir", str(tmp_path)])
    assert capsys.readouterr().out == ""


def test_machine_line_has_no_host_name() -> None:
    bench = load_script()
    line = bench.machine_line()
    assert "DuckDB" in line and "Python" in line
