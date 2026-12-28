import argparse
import io
import json

import pytest

from navifield import watch
from navifield.local_cli import main


def parse(*args):
    parser = argparse.ArgumentParser()
    watch.register(parser.add_subparsers())
    return parser.parse_args(["watch", *map(str, args)])


def simulated(args, callback, limit=12):
    now = [0.0]
    events = io.StringIO()

    def append(interval):
        now[0] += interval
        assert now[0] <= limit
        callback(now[0])

    code, row = watch.observe(args, events, clock=lambda: now[0], sleep=append)
    return code, row, [json.loads(s) for s in events.getvalue().splitlines()]


def test_complete_marker_not_convergence(tmp_path, capsys):
    path = tmp_path / "case.log"
    path.write_text("deltaT = 1e-06\nTime = 0.000001s\nTime = 2e-06 s\nEnd\n")
    events = tmp_path / "events.jsonl"
    argv = ["watch", "--log", str(path), "--events", str(events)]
    assert main(argv) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert (
        row["time_s"] == 2e-6 and row["steps"] == 2 and not row["convergence_verified"]
    )
    assert row["event"] == "end_marker"
    assert main(argv) == 2
    assert len(events.read_text().splitlines()) == 1


def test_incremental_partial_time_no_end_and_deadline(tmp_path):
    path = tmp_path / "case.log"
    chunks = ["Time = 1", "s\n", "Time = 2s\n", "ExecutionTime = 1\n"]

    def append(t):
        with path.open("a") as f:
            f.write(chunks[int(t) - 1])

    code, row, events = simulated(
        parse("--log", path, "--timeout", 4, "--interval", 1), append
    )
    assert code == 3 and row["event"] == "timeout" and row["steps"] == 2
    assert row["time_s"] == 2 and row["checks"] == 5
    assert events[-1]["event"] == "timeout"


@pytest.mark.parametrize(
    ("line", "event"),
    [
        ("FOAM FATAL ERROR", "fatal"),
        ("Floating point exception", "fatal"),
        ("Solving for p, Initial residual = nan", "fatal"),
        ("Courant Number mean: 0.1 max: 1.1", "courant_limit"),
        (
            "trapFpe: Floating point exception trapping enabled (FOAM_SIGFPE).",
            "end_marker",
        ),
    ],
)
def test_error_precedes_terminal(tmp_path, line, event):
    path = tmp_path / "log"
    path.write_text(f"{line}\nEnd\n")
    code, row, _ = simulated(parse("--log", path, "--max-co", "1"), lambda _: None)
    assert row["event"] == event and code == int(event != "end_marker")


def test_replaced_detected_even_at_same_size(tmp_path):
    path = tmp_path / "log"
    path.write_bytes(b"Time = 1s\n")
    code, row, _ = simulated(
        parse("--log", path), lambda _: path.write_bytes(b"Time = 0s\n")
    )
    assert code == 1 and row["event"] == "input_replaced"


def test_heartbeat_is_not_case_progress(tmp_path):
    path = tmp_path / "batch.json"

    def tick(t):
        path.write_text(
            json.dumps(
                {
                    "time": t,
                    "alive": True,
                    "done": 2,
                    "plan": [1, 2, 3],
                    "state": {"phase": "launch", "tag": "A", "key": "07"},
                    "current_phase": "solve",
                    "time_s": 0.3,
                    "recent_residuals": {"p": -0.02},
                    "proof": [str(t)],
                }
            )
        )

    tick(1)
    code, row, events = simulated(
        parse("--status-json", path, "--interval", 1, "--stall", 4), tick
    )
    assert code == 3 and row["event"] == "no_progress" and len(events) == 2
    assert row["phase"] == "solve" and row["max_abs_residual"] == 0.02
    assert "proof" not in row and row["reported_alive"] is True


@pytest.mark.parametrize(
    ("alive", "done", "issues", "event"),
    [
        (False, 1, [], "inactive_before_target"),
        (False, 2, [], "plan_count_reached"),
        (True, 2, ["failure"], "producer_alert"),
    ],
)
def test_status(tmp_path, alive, done, issues, event):
    path = tmp_path / "status.json"
    path.write_text(
        json.dumps({"alive": alive, "done": done, "issues": issues, "plan": [1, 2]})
    )
    _, row, _ = simulated(parse("--status-json", path), lambda _: None)
    assert row["event"] == event and not row["convergence_verified"]


def test_incremental_table(tmp_path):
    path = tmp_path / "table.csv"
    path.write_bytes(b"\xef\xbb\xbf1,5\n2,")

    def tick(_):
        with path.open("ab") as f:
            f.write(b"8\n")

    code, row, events = simulated(
        parse("--csv", path, "--samples", 2, "--value-column", 2), tick
    )
    assert row["event"] == "sample_target" and row["mean"] == 6.5 and code == 0
    assert events[0]["samples"] == 1 and len(events) == 2


@pytest.mark.parametrize("s", ["1,2\n1,3\n", "1,nan\n", "0,hello\n", "1,inf\n", "1\n"])
def test_invalid_table(tmp_path, s, capsys):
    path = tmp_path / "table.csv"
    path.write_text(s)
    assert main(["watch", "--csv", str(path), "--value-column", "2", "--snapshot"]) == 2
    assert json.loads(capsys.readouterr().out)["event"] == "invalid"


def test_events_never_create_or_replace_input(tmp_path):
    path = tmp_path / "future"
    assert main(["watch", "--log", str(path), "--events", str(path), "--snapshot"]) == 2
    assert not path.exists()


@pytest.mark.parametrize(
    "phase,inner", [("solve", "failed"), (" FAILED ", "done"), ("cancelled", "launch")]
)
def test_failed_phase_overrides_done_count(tmp_path, phase, inner):
    src = tmp_path / "batch.json"
    src.write_text(
        json.dumps(
            {
                "done": 1,
                "plan": [1],
                "alive": False,
                "current_phase": phase,
                "state": {"phase": inner},
            }
        )
    )
    code, row, _ = simulated(parse("--status-json", src, "--snapshot"), lambda _: None)
    assert code == 1 and row["event"] == "producer_alert"


def test_snapshot_tail_and_missing(tmp_path):
    src = tmp_path / "file"

    def read(*argv):
        return simulated(parse("--snapshot", *argv), lambda _: None)[:2]

    assert read("--log", src)[0] == 1
    src.write_bytes(b"Time = 1s\nEnd")
    assert read("--log", src)[1]["event"] == "end_marker"
    src.write_bytes(b"1,2\n2,3")
    code, row = read("--csv", src, "--value-column", 2)
    assert code == 1 and row["partial_row_pending"] and row["samples"] == 1


def batch_state(path, **changes):
    data = {
        "time": 12,
        "time_s": 0.2,
        "alive": True,
        "current_phase": "solve",
        "state": {
            "phase": "launch",
            "tag": "group",
            "key": "case",
            "steps": 10,
            "dt": 0.1,
            "end": 1,
        },
        "plan": [1, 2, 3],
        "done": 1,
        "recent_residuals": {"physical_balance": -0.25},
        "recent_co": 0.4,
        "proof": ["private"],
    }
    path.write_text(json.dumps({**data, **changes}), encoding="utf-8")


def test_mixed_snapshot_returns_one_line_with_separate_sources(tmp_path, capsys):
    log, table, batch = (
        tmp_path / name for name in ("flow.log", "flow.csv", "batch.json")
    )
    log.write_bytes(b"deltaT = 4e-05\nTime = 1s\ndeltaT = 6e-05\nTime = 2s\n")
    table.write_bytes(b"1,0,10\n2,0,16\n3,0,4\n")
    batch_state(batch)
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    args = [
        "watch",
        "--csv",
        str(table),
        "--value-column",
        "3",
        "--status-json",
        str(batch),
        "--log",
        str(log),
        "--snapshot",
    ]
    assert main(args) == 0
    [line] = capsys.readouterr().out.splitlines()
    report = json.loads(line)
    assert (
        report["schema"] == "navifield.watch.batch/1" and report["event"] == "snapshot"
    )
    assert (
        report["checks"] == 1
        and not report["convergence_verified"]
        and not report["solver_started"]
    )
    a, b, c = report["rows"]
    assert (a["kind"], a["steps"], a["time_s"], a["delta_t_s"], a["end_seen"]) == (
        "log",
        2,
        2,
        6e-05,
        False,
    )
    assert (b["kind"], b["samples"], b["time_s"], b["last"], b["mean"]) == (
        "csv",
        3,
        3,
        4,
        10,
    )
    assert (c["kind"], c["active_step"], c["steps_total"], c["done"], c["total"]) == (
        "status_json",
        2,
        10,
        1,
        3,
    )
    assert (
        c["phase"] == "solve"
        and c["launcher_phase"] == "launch"
        and c["case_fraction"] == 0.2
    )
    assert c["residual_source"] == "producer" and c["max_abs_residual"] == 0.25
    assert "private" not in line and "proof" not in line
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}


def test_wait_for_any_table_in_eight_batches_without_reparsing_status(
    tmp_path, monkeypatch
):
    log, table, batch = (
        tmp_path / name for name in ("run.log", "run.csv", "batch.json")
    )
    log.write_bytes(b"Time = 1s\n")
    batch_state(batch)
    reads = []
    original = watch._status

    def read_status(path):
        reads.append(path)
        return original(path)

    monkeypatch.setattr(watch, "_status", read_status)

    def append(t):
        with table.open("a", encoding="utf-8") as stream:
            for i in range(10):
                n = int(t) * 10 + i + 1
                stream.write(f"{n},{n**2}\n")

    append(0)
    args = parse(
        "--log",
        log,
        "--csv",
        table,
        "--value-column",
        2,
        "--samples",
        80,
        "--status-json",
        batch,
        "--until",
        "any",
        "--interval",
        1,
        "--timeout",
        10,
    )
    code, report, events = simulated(args, append)
    assert code == 0 and report["event"] == "target_reached" and report["checks"] == 8
    assert reads == [batch]
    assert [r["event"] for r in report["rows"]] == [
        "watching",
        "sample_target",
        "watching",
    ]
    assert [e["samples"] for e in events if e["kind"] == "csv"] == list(
        range(10, 81, 10)
    )
    assert report["rows"][1]["mean"] == pytest.approx(
        sum(i**2 for i in range(1, 81)) / 80
    )
    assert report["rows"][0]["steps"] == 1 and not report["convergence_verified"]


def test_wait_for_all_does_not_recount_or_stall_on_completed_source(tmp_path):
    a, b = tmp_path / "one.log", tmp_path / "two.log"
    a.write_bytes(b"Time = 1s\nEnd\n")
    b.write_bytes(b"Time = 0\n")

    def append(t):
        with b.open("a") as stream:
            stream.write(f"Time = {t}\n")
            if t == 5:
                stream.write("End\n")

    code, report, _ = simulated(
        parse("--log", a, "--log", b, "--stall", 2, "--interval", 1), append
    )
    assert code == 0 and report["event"] == "targets_reached" and report["checks"] == 6
    assert [r["steps"] for r in report["rows"]] == [1, 6]


def test_independent_stall_even_though_another_file_advances(tmp_path):
    a, b = tmp_path / "quiet", tmp_path / "advancing"
    a.write_bytes(b"Time = 1\n")
    b.write_bytes(b"Time = 0\n")

    def append(t):
        with a.open("a") as stream:
            stream.write("Time = 1\n")
        with b.open("a") as stream:
            stream.write(f"Time = {t}\n")

    code, report, _ = simulated(
        parse("--log", a, "--log", b, "--interval", 1, "--stall", 3), append
    )
    assert code == 3 and report["event"] == "no_progress"
    quiet, moving = report["rows"]
    assert quiet["idle_s"] == 3 and quiet["steps"] == 1 and moving["time_s"] == 3
    assert not report["convergence_verified"]


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("FOAM FATAL ERROR\nEnd\n", "fatal"),
        ("Time = 0.5\nEnd\n", "time_regressed"),
        ("End\nTime = 2\n", "input_restarted"),
        ("Courant Number mean: 1 max: 2\n", "courant_limit"),
    ],
)
def test_alert_in_a_different_file_precedes_target(tmp_path, line, reason):
    a, b = tmp_path / "first", tmp_path / "second"
    a.write_bytes(b"Time = 1\nEnd\n")
    b.write_text("Time = 1\n" + line)
    code, report, _ = simulated(
        parse("--log", a, "--log", b, "--until", "any", "--max-co", 1), lambda _: None
    )
    assert (
        code == 1 and report["event"] == reason and report["rows"][1]["event"] == reason
    )


def test_completed_source_can_still_report_late_fatal(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"Time = 1\nEnd\n")
    b.write_bytes(b"Time = 1\n")

    def append(_):
        with a.open("a") as stream:
            stream.write("FOAM FATAL ERROR\n")
        with b.open("a") as stream:
            stream.write("End\n")

    code, report, _ = simulated(parse("--log", a, "--log", b), append)
    assert code == 1 and report["event"] == "fatal" and report["checks"] == 2


def test_combined_targets_and_small_roundoff(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"Time = 2.0e-5s\n")
    b.write_bytes(b"1e-5,1\n1.999999999999997e-5,2\n")
    code, report, _ = simulated(
        parse(
            "--log",
            a,
            "--csv",
            b,
            "--value-column",
            2,
            "--samples",
            2,
            "--target-time",
            2e-5,
        ),
        lambda _: None,
    )
    assert code == 0 and [r["event"] for r in report["rows"]] == [
        "time_target",
        "sample_target",
    ]
    a.write_bytes(b"Time = 1.99e-5s\nEnd\n")
    code, row, _ = simulated(parse("--log", a, "--target-time", 2e-5), lambda _: None)
    assert code == 1 and row["event"] == "end_before_target"


def test_torn_batch_update_does_not_hide_alert(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"Time = 0\nEnd\n")
    b.write_text("{")

    def complete(_):
        batch_state(b, done=3, alive=False, state={"exit_code": 1})

    code, report, _ = simulated(
        parse("--log", a, "--status-json", b, "--until", "any"), complete
    )
    assert code == 1 and report["event"] == "producer_alert" and report["checks"] == 2


def test_batch_target_and_step_inference_guard(tmp_path):
    p = tmp_path / "status.json"
    batch_state(p, time_s=0.26)
    code, row, _ = simulated(
        parse("--status-json", p, "--target-done", 1), lambda _: None
    )
    assert code == 0 and row["event"] == "batch_target" and "active_step" not in row
    code, row, _ = simulated(
        parse("--status-json", p, "--target-done", 4), lambda _: None
    )
    assert code == 2 and row["event"] == "invalid"


def test_status_regression_and_unchanged_sources_do_not_mask_failure(tmp_path):
    p = tmp_path / "status.json"
    batch_state(p, time_s=0.6)
    code, row, _ = simulated(
        parse("--status-json", p), lambda _: batch_state(p, time_s=0.1)
    )
    assert code == 1 and row["event"] == "batch_regressed"


def test_event_path_must_differ_from_every_input(tmp_path, capsys):
    a, b = tmp_path / "a", tmp_path / "b"
    assert (
        main(
            [
                "watch",
                "--log",
                str(a),
                "--log",
                str(b),
                "--events",
                str(b),
                "--snapshot",
            ]
        )
        == 2
    )
    assert not b.exists()
    assert main(["watch", "--log", str(a), "--log", str(a), "--snapshot"]) == 2
    assert all(
        json.loads(s)["event"] == "invalid"
        for s in capsys.readouterr().out.splitlines()
    )
