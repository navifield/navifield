"""An exit record and log evidence have separate acceptance criteria."""

import hashlib
import json

import pytest

from navifield.local_cli import main


def setup(tmp_path, **changes):
    log = tmp_path / "log.simpleFoam"
    log.write_bytes(
        b"Exec : simpleFoam\nTime = 1\nExecutionTime = 1 s  ClockTime = 2 s\nEnd\n"
    )
    rec = {
        "schema": "navifield.job-exit/1",
        "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        "exit_code": 0,
        "check_mesh_ok": True,
        "cells": 20,
        "reason": "completed",
        "elapsed_s": 2.1,
        "solver_started": True,
        "job_empty": True,
    }
    exit_file = tmp_path / "exit.json"
    exit_file.write_text(json.dumps({**rec, **changes}))
    return [
        "watch-run",
        "--log",
        str(log),
        "--report",
        str(tmp_path / "result.html"),
        "--timeout",
        "0.2",
        "--exit-file",
        str(exit_file),
    ]


def test_end_does_not_verify_engineering(tmp_path, capsys):
    cmd = setup(tmp_path)
    assert main(cmd) == 0
    short = json.loads(capsys.readouterr().out)
    assert short["process_verified"] and not short["convergence_verified"]
    assert "residuals" not in short
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["process"]["exit_code"] == 0
    assert result["event"] == "end_marker"
    assert not result["convergence_verified"]
    assert "log.simpleFoam" in (tmp_path / "result.html").read_text(encoding="utf8")
    assert main(cmd) != 0
    assert result == json.loads((tmp_path / "result.json").read_bytes())


@pytest.mark.parametrize(
    "change",
    [
        {"log_sha256": "0" * 64},
        {"exit_code": 1},
        {"solver_started": False},
        {"job_empty": False},
        {"check_mesh_ok": False},
        {"cells": True},
        {"reason": "failed"},
        {"elapsed_s": -1},
        {"schema": "unknown"},
        {"exit_code": False},
    ],
)
def test_bad_exit_does_not_turn_green(tmp_path, change):
    assert main(setup(tmp_path, **change)) != 0
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert not result["process_verified"] and not result["convergence_verified"]


def test_missing_exit_bounded(tmp_path):
    cmd = setup(tmp_path)
    (tmp_path / "exit.json").unlink()
    assert main(cmd) != 0
    row = json.loads((tmp_path / "result.json").read_bytes())
    assert "No exit record" in row["process_error"]


def test_no_receipt_requested(tmp_path):
    assert main(setup(tmp_path)[:-2]) == 0
    row = json.loads((tmp_path / "result.json").read_bytes())
    assert not row["process_verified"]
    assert "process" not in row


def test_collision_before_wait(tmp_path):
    argv = setup(tmp_path)
    argv[-1] = str(tmp_path / "result.json")
    assert main(argv) == 2
    assert not (tmp_path / "result.html").exists()


@pytest.mark.parametrize("initial, expected", [("0.000001", True), ("0.000002", False)])
def test_one_closeout_with_declared_limits(tmp_path, initial, expected, capsys):
    cmd = setup(tmp_path)
    path = tmp_path / "fvSolution"
    path.write_text(
        "SIMPLE { residualControl { p 2e-6; U 2e-6; k 5e-6; omega 5e-6; } }"
    )
    log = tmp_path / "log.simpleFoam"
    equations = "".join(
        f"smoothSolver: Solving for {name}, Initial residual = {initial}, Final residual = 1e-8, No Iterations 2\n"
        for name in ("p", "Ux", "Uy", "Uz", "k", "omega")
    )
    log.write_bytes(
        (
            "Exec : simpleFoam\nTime = 1\n"
            + equations
            + "ExecutionTime = 1 s  ClockTime = 2 s\nSIMPLE solution converged in 1 iterations\nEnd\n"
        ).encode()
    )
    exit_path = tmp_path / "exit.json"
    exit_data = json.loads(exit_path.read_bytes())
    exit_data["log_sha256"] = hashlib.sha256(log.read_bytes()).hexdigest()
    exit_path.write_text(json.dumps(exit_data))
    assert (main(cmd + ["--fv-solution", str(path)]) == 0) is expected
    summary = json.loads(capsys.readouterr().out)
    data = json.loads((tmp_path / "result.json").read_bytes())
    assert summary["residual_control"]["met"] is expected
    assert data["residual_control"]["met"] is expected
    assert data["process_verified"] and not data["convergence_verified"]
    assert len(data["residual_control"]["equations"]) == 6
    assert "SIMPLE" in (tmp_path / "result.html").read_text(encoding="utf8")


def test_ambiguous_receipt(tmp_path):
    cmd = setup(tmp_path)
    record = tmp_path / "exit.json"
    record.write_text('{"exit_code":1,' + record.read_text()[1:])
    assert main(cmd) != 0
    data = json.loads((tmp_path / "result.json").read_bytes())
    assert not data["process_verified"] and "Duplicate" in data["process_error"]


def test_same_length_log_change_before_exit(tmp_path, monkeypatch):
    from navifield import watch

    cmd = setup(tmp_path)
    original = watch.watch_log

    def replace_file(path, **kwargs):
        result = original(path, **kwargs)
        path.write_bytes(path.read_bytes().replace(b"Time = 1", b"Time = 9"))
        receipt = tmp_path / "exit.json"
        row = json.loads(receipt.read_bytes())
        row["log_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(row))
        return result

    monkeypatch.setattr(watch, "watch_log", replace_file)
    solution = tmp_path / "fvSolution"
    solution.write_text(
        "SIMPLE { residualControl { p 2e-6; U 2e-6; k 5e-6; omega 5e-6; } }"
    )
    cmd.extend(["--fv-solution", str(solution)])
    assert main(cmd) != 0
    row = json.loads((tmp_path / "result.json").read_bytes())
    assert "Observed bytes" in row["process_error"]
    assert row["residual_control"]["status"] == "indeterminate"
    assert "宿主退出状态" in row["residual_control"]["reason"]
    assert not row["process_verified"]
