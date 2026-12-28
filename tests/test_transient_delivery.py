"""Exercise CLI, original byte binding, physical clock and no-write verification."""

import hashlib
import json

import pytest

from navifield.local_cli import main
from navifield.transient_check import host_flow


def plan(tmp_path, **updates):
    log = tmp_path / "run.log"
    text = "Exec : pimpleFoam\nCreate mesh for time = 0\nSelecting RAS turbulence model kOmegaSST\n"
    for n in range(1, 4):
        text += f"Courant Number mean: 0.05 max: 0.7\nTime = {n * 3e-5:.6f}\nPIMPLE: iteration 1\n"
        for field in ("Ux", "Uy", "Uz", "p", "p", "k", "omega"):
            text += f"GAMG: Solving for {field}, Initial residual = 1e-4, Final residual = 2e-10, No Iterations 3\n"
            if field == "p":
                text += "time step continuity errors : sum local = 1e-8, global = 2e-10, cumulative = 4e-7\n"
        text += f"ExecutionTime = {n} s  ClockTime = {n} s\n"
    log.write_bytes((text + "End\n").encode())
    receipt = tmp_path / "done.json"
    evidence = {
        "schema": "navifield.job-exit/1",
        "solver_started": True,
        "exit_code": 0,
        "job_empty": True,
        "elapsed_s": 4.0,
        "reason": "completed",
        "check_mesh_ok": True,
        "cells": 4200,
        "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
        "flow_check": {
            "inlet_mL_min": 50.0,
            "outlet_mL_min": 50.0,
            "flow_error": 0.0,
            "body_flux_error": 0.0,
            "fields_sha256": "1" * 64,
            "body_m3_s": 8.33e-7,
            "section_faces": 256,
            "checkpoints": [
                {
                    "step": 1,
                    "time_s": 1.0,
                    "max_speed_m_s": 1.125,
                    "p_range_m2_s2": [-1, 2],
                    "fields_sha256": "1" * 64,
                    "ignored": "private",
                }
            ],
            "passed": True,
        },
    }
    evidence.update(updates)
    receipt.write_text(json.dumps(evidence), encoding="utf8")
    return [
        "watch-run",
        "--log",
        str(log),
        "--exit-file",
        str(receipt),
        "--solver",
        "pimpleFoam",
        "--events",
        str(tmp_path / "progress.jsonl"),
        "--milestone-steps",
        "20",
        "--heartbeat",
        "20",
        "--target-time",
        "9e-5",
        "--max-co",
        "1",
        "--expected-dt",
        "3e-5",
        "--expected-steps",
        "3",
        "--require-flow",
        "--report",
        str(tmp_path / "report.html"),
        "--timeout",
        "2",
    ]


def test_verify_report_keeps_file_digests_and_dates(tmp_path, capsys):
    cmd = plan(tmp_path)
    assert main(cmd) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["transient_check"]["status"] == "passed"
    report = tmp_path / "report.html"
    data = tmp_path / "report.json"
    flow = json.loads(data.read_bytes())["flow_check"]
    assert (
        flow["passed"] and flow["body_m3_s"] == 8.33e-7 and flow["section_faces"] == 256
    )
    assert "ignored" not in flow["checkpoints"][0]
    assert "1.125" in report.read_text(encoding="utf8")
    assert row["json_sha256"] == hashlib.sha256(data.read_bytes()).hexdigest()
    times = report.stat().st_mtime_ns, data.stat().st_mtime_ns
    verify = [
        "verify-report",
        "--report",
        str(report),
        "--expected-sha256",
        row["json_sha256"],
    ]
    assert main(verify) == 0
    assert json.loads(capsys.readouterr().out)["pair_verified"]
    assert (report.stat().st_mtime_ns, data.stat().st_mtime_ns) == times
    report.write_bytes(report.read_bytes() + b"\nchanged")
    assert main(verify) != 0


@pytest.mark.parametrize(
    "flag,value",
    [
        ("--expected-steps", "2"),
        ("--target-time", "0.00012"),
        ("--expected-dt", "1e-5"),
        ("--max-co", "0.1"),
    ],
)
def test_mismatch_never_passes(tmp_path, flag, value):
    cmd = plan(tmp_path)
    cmd[cmd.index(flag) + 1] = value
    assert main(cmd) != 0
    row = json.loads((tmp_path / "report.json").read_bytes())
    assert row["transient_check"]["status"] != "passed"
    assert not row["convergence_verified"]


def test_invalid_host_flow(tmp_path):
    cmd = plan(tmp_path, flow_check={"passed": True})
    assert main(cmd) != 0
    row = json.loads((tmp_path / "report.json").read_bytes())
    assert not row["process_verified"]
    assert "flow_check" not in row


@pytest.mark.parametrize(
    "value", [None, True, {"passed": 1}, {"passed": True, "inlet_mL_min": float("nan")}]
)
def test_invalid_receipt_values(value):
    with pytest.raises(ValueError):
        host_flow(value)


def test_nonconverged_cannot_be_a_clean_delivery():
    from navifield.transient_check import assess

    data = {
        "event": "end_marker",
        "end_seen": True,
        "log_complete": True,
        "completed_steps": 2,
        "steps": 2,
        "pimple_nonconverged_steps": 1,
    }
    row = assess(data, expected_steps=2, expected_dt=1, target_time=2, max_co=1)
    assert row["status"] == "failed" and not row["checks"]["complete"]


@pytest.mark.parametrize(
    "extra",
    [
        {"section_faces": True},
        {"body_m3_s": float("inf")},
        {"checkpoints": [1]},
        {"checkpoints": [{"step": 1, "time_s": -1}]},
        {
            "checkpoints": [
                {
                    "step": 1,
                    "time_s": 1,
                    "fields_sha256": "a" * 64,
                    "p_range_m2_s2": [1, -1],
                }
            ]
        },
        {"checkpoints": [{"step": 1, "time_s": 1, "fields_sha256": "a" * 64}] * 2},
    ],
)
def test_invalid_optional_flow_metrics(extra):
    with pytest.raises(ValueError):
        host_flow(
            dict(
                passed=True,
                inlet_mL_min=2,
                outlet_mL_min=2,
                flow_error=0,
                body_flux_error=0,
                fields_sha256="a" * 64,
                **extra,
            )
        )
