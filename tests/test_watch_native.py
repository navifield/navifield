import json

import pytest

from navifield import watch
from navifield.local_cli import main

HEADER = (
    'Exec  : "C:\\Program Files\\foam\\bin\\simpleFoam.exe" -case private-path\r\n'
    "trapFpe: Floating point exception trapping enabled (FOAM_SIGFPE).\r\n"
    "--> FOAM Warning : allowSystemOperations : sample warning\r\n"
)
STEP = (
    "Time = 41\r\n"
    "smoothSolver: Solving for Ux, Initial residual = 2.1e-5, Final residual = 9e-8, No Iterations 2\r\n"
    "GAMG: Solving for p, Initial residual = 3e-5, Final residual = 5e-8, No Iterations 4\r\n"
    "time step continuity errors : sum local = 1.2e-5, global = -1.1e-7, cumulative = 0.33\r\n"
    "ExecutionTime = 14.7 s  ClockTime = 15 s\r\n"
)


def test_steady_resume_one_record_accurate_axis_and_no_details_leaked(tmp_path, capsys):
    path = tmp_path / "solver.log"
    record = tmp_path / "monitor.json"
    text = HEADER + STEP + STEP.replace("41", "42")
    text += "SIMPLE solution converged in 42 iterations\r\nEnd\r\n"
    path.write_bytes(text.encode())
    assert main(["watch", "--log", str(path), "--record", str(record)]) == 0
    [line] = capsys.readouterr().out.splitlines()
    row = json.loads(line)
    assert row == json.loads(record.read_text(encoding="utf-8"))
    assert row["schema"] == "navifield.watch/1"
    assert row["solver"] == "simpleFoam" and row["axis"] == "iteration"
    assert row["first_iteration"] == 41 and row["last_iteration"] == 42
    assert row["steps"] == 2 and row["reported_converged_iteration"] == 42
    assert row["event"] == "end_marker" and row["end_seen"]
    assert not row["convergence_verified"] and not row["solver_started"]
    assert "time_s" not in row and "first_time_s" not in row
    assert "private-path" not in line and "sample warning" not in line
    assert row["execution_s"] == 14.7 and row["clock_s"] == 15
    assert row["timing_iteration"] == 42
    assert row["residuals"]["Ux"] == {"initial": 2.1e-5, "final": 9e-8, "iterations": 2}
    assert row["max_abs_residual"] == row["residuals"]["p"]["initial"] == 3e-5
    assert row["continuity"] == {
        "sum_local": 1.2e-5,
        "global": -1.1e-7,
        "cumulative": 0.33,
    }
    assert row["alerts"] == ["allow_system_operations"]
    evidence = row["evidence"]
    assert (
        evidence["first_iteration_line"] == 4 and evidence["last_iteration_line"] == 9
    )
    assert evidence["end_line"] == 15 and evidence["bytes"] == len(text.encode())
    assert path.read_bytes() == text.encode()


def test_blocking_incremental_append_and_silent_api(tmp_path, monkeypatch, capsys):
    path, events, record = (tmp_path / name for name in ("log", "events", "result"))
    chunks = [
        HEADER[:-3],
        HEADER[-3:] + STEP[:24],
        STEP[24:],
        "Time = 42\n",
        "Time = 43\nE",
        "nd\n",
    ]
    seconds = 0

    def tick(interval):
        nonlocal seconds
        seconds += interval
        with path.open("ab") as f:
            f.write(chunks.pop(0).encode())

    monkeypatch.setattr(watch.time, "monotonic", lambda: seconds)
    monkeypatch.setattr(watch.time, "sleep", tick)
    code, row = watch.watch_log(
        str(path), interval=1, stall=3, timeout=8, record=record, events=events
    )
    assert capsys.readouterr().out == ""
    assert code == 0 and row["event"] == "end_marker" and row["steps"] == 3
    assert row["checks"] == 7 and row["waited_s"] == 6
    assert row["last_iteration"] == 43 and row["timing_iteration"] == 41
    assert row["residuals"] == {} and "continuity" not in row
    assert "max_abs_residual" not in row and "no_convergence_marker" in row["alerts"]
    entries = [json.loads(e) for e in events.read_text().splitlines()]
    assert entries[-1]["event"] == "end_marker" and entries[-1]["after_s"] == 6
    assert not any("residuals" in e for e in entries[:-1])
    assert json.loads(record.read_text()) == row


@pytest.mark.parametrize(
    ("tail", "event"),
    [
        ("Time = 40", "time_regressed"),
        ("End\nTime = 42", "input_restarted"),
        ("Exec : simpleFoam", "input_restarted"),
        (
            "SIMPLE solution did not converge in 41 iterations",
            "reported_nonconvergence",
        ),
        ("--> FOAM FATAL IO ERROR", "fatal"),
        ("Floating point exception", "fatal"),
        (
            "time step continuity errors : sum local = 0, global = -inf, cumulative = 2",
            "fatal",
        ),
        (
            "Solving for p, Initial residual = 1e999, Final residual = 0, No Iterations 1",
            "fatal",
        ),
        (
            "Solving for p, Initial residual = 0.1, Final residual = nan, No Iterations 1",
            "fatal",
        ),
    ],
)
def test_alerts_override_end_marker(tmp_path, tail, event):
    src = tmp_path / "log"
    src.write_bytes((HEADER + STEP + tail + "\nEnd\n").encode())
    code, row = watch.watch_log(src)
    assert code == 1 and row["event"] == event and row["end_seen"]
    assert not row["convergence_verified"]
    assert row["last_iteration"] == 41
    json.dumps(row, allow_nan=False)


@pytest.mark.parametrize(
    ("stall", "timeout", "event"), [(2, 3, "no_progress"), (3, 2, "timeout")]
)
def test_repeated_step_and_heartbeat_do_not_reset_idle(
    tmp_path, monkeypatch, stall, timeout, event
):
    src = tmp_path / "log"
    src.write_bytes(STEP.encode())
    seconds = 0

    def tick(interval):
        nonlocal seconds
        seconds += interval
        with src.open("ab") as f:
            f.write(STEP.encode())

    monkeypatch.setattr(watch.time, "monotonic", lambda: seconds)
    monkeypatch.setattr(watch.time, "sleep", tick)
    code, row = watch.watch_log(
        src, solver="simpleFoam", interval=1, stall=stall, timeout=timeout
    )
    assert code == 3 and row["event"] == event and row["steps"] == 1
    assert row["waited_s"] == 2 and not row["end_seen"]
    assert row["clock_s"] == 15 and "time_s" not in row


@pytest.mark.parametrize(
    ("tail", "code", "event"),
    [
        (b"End", 0, "end_marker"),
        (b"Floating point exception", 1, "fatal"),
        (b"SIMPLE solution converged in 41 iterations\n", 1, "exited_without_end"),
    ],
)
def test_exit_marker_rechecks_last_append_and_handles_unterminated_tail(
    tmp_path, monkeypatch, tail, code, event
):
    src, marker = tmp_path / "log", tmp_path / "exit"
    src.write_bytes((HEADER + STEP).encode())
    original = watch._Stream.poll
    calls = []

    def poll(stream, *, finished=False):
        row = original(stream, finished=finished)
        calls.append(finished)
        if not finished:
            with src.open("ab") as f:
                f.write(tail)
            marker.write_bytes(b"\xff\xfe")
        return row

    monkeypatch.setattr(watch._Stream, "poll", poll)
    actual, row = watch.watch_log(src, exit_file=marker)
    assert actual == code and row["event"] == event and row["checks"] == 1
    assert calls == [False, True] and not row["convergence_verified"]


def test_exit_marker_without_log_or_progress(tmp_path):
    marker = tmp_path / "exit"
    marker.touch()
    path = tmp_path / "log"
    code, row = watch.watch_log(path, exit_file=marker)
    assert code == 1 and row["event"] == "exited_without_end"
    assert not path.exists()
    path.write_bytes(b"Exec : simpleFoam\nEnd\n")
    code, row = watch.watch_log(path)
    assert code == 1 and row["event"] == "incomplete_log"


def test_do_not_reinterpret_seconds_or_conflicting_solver(tmp_path, capsys):
    src = tmp_path / "log.simpleFoam"
    src.write_bytes(b"Exec : pimpleFoam\nTime = 41\nEnd\n")
    code, row = watch.watch_log(src)
    assert code == 1 and row["event"] == "incomplete_log"
    assert row["time_s"] == 41 and "last_iteration" not in row
    assert watch.watch_log(src, solver="simpleFoam")[0] == 2
    src.write_bytes((HEADER + STEP + "End\n").encode())
    assert main(["watch", "--log", str(src), "--target-time", "1"]) == 2
    assert json.loads(capsys.readouterr().out)["event"] == "invalid"


def test_no_input_output_aliases_or_overwrite(tmp_path):
    path, other = tmp_path / "future", tmp_path / "other"
    for paths in (
        {"record": path},
        {"record": other, "events": other},
        {"exit_file": other, "record": other},
        {"exit_file": path},
    ):
        assert watch.watch_log(path, snapshot=True, **paths)[0] == 2
    assert not path.exists() and not other.exists()
    other.write_text("keep")
    assert watch.watch_log(path, snapshot=True, record=other)[0] == 2
    assert other.read_text() == "keep"
    assert watch.watch_log(path, stall=float("nan"))[0] == 2


def test_iteration_gap_keeps_seen_count_and_optional_timing(tmp_path):
    path = tmp_path / "log"
    path.write_bytes(b"Time = 41\nTime = 44\nbounding k, min: -0.1\nEnd\n")
    code, row = watch.watch_log(path, solver="simpleFoam")
    assert code == 0 and row["steps"] == 2 and row["last_iteration"] == 44
    assert set(row["alerts"]) >= {"bounding", "iteration_gap", "no_convergence_marker"}
    assert "clock_s" not in row and "execution_s" not in row
