import hashlib
import json

import pytest

from navifield import watch
from navifield.local_cli import main

HEADER = (
    'Exec : "C:\\Open FOAM\\bin\\pimpleFoam.exe" -case hidden\n'
    "sigFpe: Floating point exception trapping enabled (FOAM_SIGFPE).\n"
    "Create mesh for time = 0\n"
    "Selecting RAS turbulence model kOmegaSST\n"
)


def step(t, co=0.7, *, clock=7, dt=None):
    prefix = f"Courant Number mean: 0.08 max: {co}\n"
    if dt is not None:
        prefix += f"deltaT = {dt}\n"
    prefix += f"Time = {t}\nPIMPLE: iteration 1\n"
    for name in ("Ux", "Uy", "Uz", "p", "p", "k", "omega"):
        initial = "3e-6" if name == "p" and "for p," in prefix else "4e-5"
        prefix += (
            f"GAMG: Solving for {name}, Initial residual = {initial}, "
            "Final residual = 4e-9, No Iterations 2\n"
        )
        if name == "p":
            prefix += f"time step continuity errors : sum local = {initial}, global = -7e-8, cumulative = 0.026\n"
    return prefix + f"ExecutionTime = {clock} s  ClockTime = {clock} s\n"


def read(tmp_path, text, **kwargs):
    path = tmp_path / "log"
    path.write_bytes(text.encode())
    return watch.watch_log(path, snapshot=True, **kwargs)


def test_realistic_fixed_steps_two_corrections_and_clock(tmp_path):
    text = HEADER + step("3e-05") + step("6e-05", 0.8) + step("9e-05", 0.2) + "End\n"
    code, row = read(
        tmp_path,
        text.replace("\n", "\r\n"),
        target_time=9e-5,
        expected_dt=3e-5,
        max_co=1,
    )
    assert code == 0 and row["event"] == "end_marker"
    assert row["axis"] == "physical_time" and row["solver"] == "pimpleFoam"
    assert row["start_time_s"] == 0 and row["first_time_s"] == 3e-5
    assert row["last_complete_time_s"] == row["timing_time_s"] == row["time_s"] == 9e-5
    assert row["target_reached"] and row["dt_verified"] and row["log_complete"]
    assert row["steps"] == row["completed_steps"] == 3 and "first_iteration" not in row
    assert (
        row["first_delta_t_s"]
        == row["max_delta_t_s"]
        == row["min_delta_t_s"]
        == row["delta_t_s"]
        == 3e-5
    )
    assert (row["first_co"], row["peak_co"], row["co"], row["max_co"]) == (
        0.7,
        0.8,
        0.2,
        1,
    )
    assert row["clock_s"] == row["execution_s"] == 7
    assert row["outer_iterations"] == 1 and row["pimple_nonconverged_steps"] == 0
    assert row["continuity"] == {
        "sum_local": 3e-6,
        "global": -7e-8,
        "cumulative": 0.026,
    }
    assert row["residuals"]["p"] == {
        "initial": 3e-6,
        "final": 4e-9,
        "iterations": 2,
        "solves": 2,
        "max_initial": 4e-5,
    }
    assert len(row["residuals"]) == 6 and "repeated_equation" not in row["alerts"]
    assert row["evidence"]["bytes"] == (tmp_path / "log").stat().st_size
    assert (
        row["evidence"]["first_time_line"]
        < row["evidence"]["last_time_line"]
        < row["evidence"]["timing_line"]
        < row["evidence"]["end_line"]
    )
    assert (
        not row["solver_started"]
        and not row["convergence_verified"]
        and "hidden" not in json.dumps(row)
    )


def test_restart_adaptive_dt_and_roundoff(tmp_path):
    text = HEADER.replace("time = 0", "time = 0.30")
    text += step("0.30003s", dt=3e-5) + step("0.30004499999999995 s", dt=1.5e-5)
    text += "PIMPLE: not converged within 2 iterations\nEnd"
    code, row = read(tmp_path, text, target_time=0.300045)
    assert code == 0 and row["target_reached"] and row["steps"] == 2
    assert (
        row["first_delta_t_s"] == 3e-5
        and row["delta_t_s"] == row["min_delta_t_s"] == 1.5e-5
    )
    assert row["start_time_s"] == 0.3 and "dt_verified" not in row
    assert (
        row["pimple_nonconverged_steps"] == 1
        and "pimple_nonconvergence" in row["alerts"]
    )
    assert not row["convergence_verified"]


@pytest.mark.parametrize(
    ("last", "event"),
    [
        ("End\n", "end_before_target"),
        ("Time = 6e-05\nEnd\n", "incomplete_log"),
        (step(6e-5).replace("for omega,", "for missing,") + "End\n", "incomplete_log"),
        (
            step(6e-5).replace("time step continuity errors", "unrecognized") + "End\n",
            "incomplete_log",
        ),
        (
            step(6e-5).replace("Courant Number", "no measurement") + "End\n",
            "incomplete_log",
        ),
        (step(6e-5).replace("ClockTime", "no clock") + "End\n", "incomplete_log"),
        (step(3e-5) + "End\n", "time_regressed"),
        (step(6e-5, clock=4) + "End\n", "time_regressed"),
        (step(9e-5, dt=3e-5) + "End\n", "time_step_mismatch"),
        (step(6e-5, dt=5e-5) + "End\n", "time_step_mismatch"),
        (step(6e-5, co=1.2) + "End\n", "courant_limit"),
        (step(6e-5, co="nan") + "End\n", "fatal"),
        (step(6e-5).replace("-7e-8", "nan") + "End\n", "fatal"),
        ("End\nTime = 6e-05\n", "input_restarted"),
        ("End\nExec : pimpleFoam\n", "input_restarted"),
        ("FOAM FATAL IO ERROR\nEnd\n", "fatal"),
        ("EXCEPTION_ACCESS_VIOLATION\nEnd\n", "fatal"),
        ("SIGSEGV\nEnd\n", "fatal"),
        ("Floating point exception\nEnd\n", "fatal"),
    ],
)
def test_failed_or_incomplete_target_never_passes(tmp_path, last, event):
    code, row = read(
        tmp_path,
        HEADER + step(3e-5) + last,
        expected_dt=3e-5,
        max_co=1,
        target_time=6e-5,
    )
    assert code == 1 and row["event"] == event
    if event != "courant_limit":
        assert not row["target_reached"]
    if event not in ("end_before_target", "courant_limit"):
        assert not row["log_complete"] and not row["dt_verified"]
    if row["steps"] > row["completed_steps"]:
        assert row["last_complete_step"]["time_s"] == 3e-5
        assert row["last_complete_step"]["continuity"]["global"] == -7e-8
    json.dumps(row, allow_nan=False)


def test_expected_dt_must_cover_first_step_and_cannot_be_assumed(tmp_path):
    code, row = read(
        tmp_path, step(3e-5) + "End\n", solver="pimpleFoam", expected_dt=3e-5
    )
    assert code == 1 and row["event"] == "time_step_unverified"
    code, row = read(tmp_path, HEADER + step(6e-5) + "End\n", expected_dt=3e-5)
    assert code == 1 and row["event"] == "time_step_mismatch"
    assert read(tmp_path, "Time = 2\nEnd\n", expected_dt=3e-5)[0] == 2
    assert read(tmp_path, HEADER + step(3e-5), target_time=float("nan"))[0] == 2


def test_cold_launch_waits_for_complete_step_end_and_bound_exit_bytes(
    tmp_path, monkeypatch, capsys
):
    path, exit_file, events = (tmp_path / n for n in ("log", "exit", "progress"))
    now = 0
    pieces = [
        HEADER,
        step(3e-5),
        step(6e-5)[:90],
        step(6e-5)[90:],
        "",
        "",
        "End\n",
        "\n",
    ]
    raw = "".join(pieces).encode()

    def tick(interval):
        nonlocal now
        now += interval
        with path.open("ab") as f:
            f.write(pieces.pop(0).encode())
        if not pieces:
            exit_file.touch()

    monkeypatch.setattr(watch.time, "monotonic", lambda: now)
    monkeypatch.setattr(watch.time, "sleep", tick)
    code, row = watch.watch_log(
        path,
        exit_file=exit_file,
        interval=1,
        stall=6,
        timeout=10,
        expected_dt=3e-5,
        target_time=6e-5,
        max_co=1,
        events=events,
        heartbeat=2,
        milestone_steps=2,
    )
    assert (
        capsys.readouterr().out == ""
        and code == 0
        and row["checks"] == 9
        and row["waited_s"] == 8
    )
    assert row["event"] == "end_marker" and row["log_complete"] and row["dt_verified"]
    assert row["observed_log_sha256"] == hashlib.sha256(raw).hexdigest()
    assert row["evidence"]["bytes"] == len(raw)
    ledger = [json.loads(line) for line in events.read_text().splitlines()]
    assert [e["event"] for e in ledger].count("milestone") == 1
    assert any(e["event"] == "heartbeat" for e in ledger)
    assert all(
        "residuals" not in e and "last_complete_step" not in e for e in ledger[:-1]
    )
    assert ledger[-1]["event"] == "end_marker" and ledger[-1]["target_reached"]


@pytest.mark.parametrize(
    ("mode", "code", "event"),
    [
        ("closed", 1, "exited_without_end"),
        ("stalled", 3, "no_progress"),
        ("timeout", 3, "timeout"),
        ("truncated", 1, "input_replaced"),
        ("late_fatal", 1, "fatal"),
        ("late_end", 0, "end_marker"),
    ],
)
def test_exit_progress_or_truncation(tmp_path, monkeypatch, mode, code, event):
    path = tmp_path / "log"
    marker = tmp_path / "exit"
    path.write_bytes(
        (HEADER + step(3e-5) + ("End\n" if mode == "late_fatal" else "")).encode()
    )
    now = 0

    def tick(interval):
        nonlocal now
        now += interval
        if mode == "truncated":
            path.write_bytes(b"Time = 0\n")
        if mode == "late_end":
            with path.open("ab") as f:
                f.write(b"End")
        if mode == "late_fatal":
            with path.open("ab") as f:
                f.write(b"FOAM FATAL ERROR\n")
        if mode in ("closed", "late_end", "late_fatal"):
            marker.touch()

    monkeypatch.setattr(watch.time, "monotonic", lambda: now)
    monkeypatch.setattr(watch.time, "sleep", tick)
    rc, row = watch.watch_log(
        path,
        target_time=3e-5,
        exit_file=marker,
        interval=1,
        stall=4,
        timeout=2 if mode == "timeout" else 8,
    )
    assert rc == code and row["event"] == event and not row["convergence_verified"]


def test_cli_final_only_and_sparse_ledger_parameters(tmp_path, capsys):
    path = tmp_path / "log"
    path.write_bytes((HEADER + step(3e-5) + "End\n").encode())
    cmd = [
        "watch",
        "--log",
        str(path),
        "--solver",
        "pimpleFoam",
        "--target-time",
        "6e-5",
        "--max-co",
        "1",
        "--expected-dt",
        "3e-5",
        "--heartbeat",
        "60",
        "--milestone-steps",
        "100",
    ]
    assert main(cmd) == 2
    capsys.readouterr()
    assert main([*cmd, "--events", str(tmp_path / "events")]) == 1
    [line] = capsys.readouterr().out.splitlines()
    assert json.loads(line)["event"] == "end_before_target"


@pytest.mark.parametrize(
    ("tail", "event"),
    [
        ("End\nTime = ", "incomplete_log"),
        ("End\nSIGSEGV", "fatal"),
        ("Time = \nEnd\n", "incomplete_log"),
    ],
)
def test_truncated_tail_never_receives_success(tmp_path, tail, event):
    code, row = read(tmp_path, HEADER + step(3e-5) + tail, target_time=3e-5)
    assert code == 1 and row["event"] == event and not row["log_complete"]
