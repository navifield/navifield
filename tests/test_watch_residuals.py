import copy
import json

import pytest

from navifield.watch import watch_log
from navifield.watch_residuals import evaluate_controls

LIMITS = "p 2e-6; U 2.e-6; k 0.000005; omega +5E-6;"
DICTIONARY = (
    """
/* SIMPLE { residualControl { p 999; } } */
FoamFile { version 2.0; format ascii; class dictionary; object fvSolution; }
solvers { p { solver GAMG; } "(U|k|omega)" { solver smoothSolver; } }
SIMPLE {
    consistent no;
    nNonOrthogonalCorrectors 0;
    // #include "not-read"
    residualControl { """
    + LIMITS
    + """ }
}
relaxationFactors { fields { p 0.25; } }
"""
)


@pytest.fixture
def case(tmp_path):
    solution = tmp_path / "fvSolution"
    solution.write_text(DICTIONARY, encoding="utf-8")
    log = tmp_path / "log"
    equations = "".join(
        f"GAMG: Solving for {f}, Initial residual = 1.2e-6, Final residual = 1e-8, No Iterations 2\n"
        for f in ("p", "Ux", "Uy", "Uz", "omega", "k")
    )
    log.write_bytes(
        (
            "Exec : simpleFoam\nTime = 400\n"
            + equations
            + "time step continuity errors : sum local = 0, global = 0, cumulative = 0\n"
            "ExecutionTime = 15 s  ClockTime = 16 s\nEnd\n"
        ).encode()
    )
    code, result = watch_log(log, snapshot=True)
    assert code == 0
    return result, solution


def test_checks_six_last_initials_without_claiming_convergence_or_writing(case):
    record, path = case
    before = copy.deepcopy(record)
    files = {item: item.read_bytes() for item in path.parent.iterdir()}
    report = evaluate_controls(record, str(path))
    assert (
        report["status"] == "met"
        and report["met"]
        and not report["convergence_verified"]
    )
    assert report["failed"] == [] and report["iteration"] == 400
    assert report["limits"] == {"p": 2e-6, "U": 2e-6, "k": 5e-6, "omega": 5e-6}
    assert len(report["equations"]) == 6
    assert all(report["equations"][f]["limit"] == 2e-6 for f in ("Ux", "Uy", "Uz", "p"))
    assert record == before and files == {
        item: item.read_bytes() for item in path.parent.iterdir()
    }
    json.dumps(report, allow_nan=False)


def test_threshold_is_strict_and_final_residual_is_not_used(case):
    record, path = case
    record["reported_converged_iteration"] = 400
    record["residuals"]["Ux"]["initial"] = 2e-6
    record["residuals"]["omega"]["initial"] = 9e-6
    path.write_text("SIMPLE { residualControl { " + LIMITS + " } }")
    report = evaluate_controls(record, path)
    assert report["status"] == "not_met" and report["met"] is False
    assert report["failed"] == ["Ux", "omega"] and not report["convergence_verified"]
    assert report["equations"]["Ux"] == {"limit": 2e-6, "initial": 2e-6, "met": False}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "PIMPLE { residualControl { " + LIMITS + " } }",
        DICTIONARY + " SIMPLE {}",
        DICTIONARY + " PIMPLE {}",
        DICTIONARY + ' #include "other"',
        DICTIONARY + " /* never closed",
        DICTIONARY.replace("ascii", "binary"),
        DICTIONARY.replace("fvSolution", "fvSchemes"),
        DICTIONARY.replace("residualControl", '"residualControl"'),
        DICTIONARY.replace("residualControl", "residualControl {} residualControl"),
        DICTIONARY.replace("consistent no;", "consistent $other;"),
        DICTIONARY.replace("SIMPLE {", "SIMPLE { nested { unknown 123; }"),
        DICTIONARY.replace("p 2e-6;", "p { tolerance 2e-6; }"),
        DICTIONARY.replace("p 2e-6;", 'p #calc "1+1";'),
        DICTIONARY.replace("p 2e-6;", "p $threshold;"),
        DICTIONARY.replace("p 2e-6;", "p 1e-5; p 2e-6;"),
        DICTIONARY.replace("p 2e-6;", ""),
        DICTIONARY.replace("p 2e-6;", "p 2e-6; T 1e-4;"),
        DICTIONARY.replace("p 2e-6;", "p 0;"),
        DICTIONARY.replace("p 2e-6;", "p -1;"),
        DICTIONARY.replace("p 2e-6;", "p nan;"),
        DICTIONARY.replace("p 2e-6;", "p 1e999;"),
        DICTIONARY.replace("p 2e-6;", 'p "2e-6";'),
        DICTIONARY.replace("U 2.e-6;", '"(U|T)" 2e-6;'),
    ],
)
def test_unsupported_ambiguous_or_dynamic_dictionaries(case, text):
    record, path = case
    path.write_text(text, encoding="utf-8")
    report = evaluate_controls(record, path)
    assert report["status"] == "unsupported" and report["met"] is None
    assert report["reason"] and not report["convergence_verified"]


@pytest.mark.parametrize(
    "change",
    [
        {"event": "fatal"},
        {"event": "timeout"},
        {"event": "no_progress"},
        {"end_seen": False},
        {"schema": "navifield.watch.batch/1"},
        {"axis": "seconds"},
        {"solver": "pimpleFoam"},
        {"first_iteration": 398},
        {"steps": True},
        {"timing_iteration": 399},
        {"reported_converged_iteration": 399},
        {"evidence": {}},
        {"residuals": {}},
        {"alerts": ["residuals_truncated"]},
    ],
)
def test_uncertain_evidence_is_not_a_pass(case, change):
    record, path = case
    report = evaluate_controls({**record, **change}, path)
    assert report["status"] == "indeterminate" and report["met"] is None
    assert report["reason"] and not report["convergence_verified"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("initial", float("nan")),
        ("initial", True),
        ("initial", -1),
        ("initial", "0.0000001"),
        ("final", float("inf")),
        ("iterations", None),
    ],
)
def test_invalid_equation(case, key, value):
    record, path = case
    record["residuals"]["Uy"][key] = value
    out = evaluate_controls(record, path)
    assert out["status"] == "indeterminate" and out["met"] is None
    json.dumps(out, allow_nan=False)


def test_missing_and_unsafe_local_files(case):
    record, path = case
    for location in (path.parent, path.parent / "missing", r"\\server\file"):
        assert evaluate_controls(record, location)["status"] == "unsupported"
    path.write_bytes(b"\x00" * (512 * 1024 + 1))
    assert evaluate_controls(record, path)["status"] == "unsupported"


@pytest.mark.parametrize(
    "needle,alert",
    [
        (b"Time = 400", "duplicate_iteration"),
        (b"GAMG: Solving for p", "repeated_equation"),
    ],
)
def test_reject_ambiguous_steps(case, tmp_path, needle, alert):
    log = tmp_path / "log"
    line = next(
        x for x in log.read_bytes().splitlines(keepends=True) if x.startswith(needle)
    )
    log.write_bytes(log.read_bytes().replace(line, line + line, 1))
    code, row = watch_log(log, snapshot=True)
    assert code == 0
    assert alert in row["alerts"]
    assert evaluate_controls(row, tmp_path / "fvSolution")["status"] == "indeterminate"
