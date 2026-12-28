"""Offline regression checks for public cavity field and probe acceptance."""

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from navifield import project, run_sources


_CAVITY = Path(__file__).resolve().parents[1] / "examples" / "cli-v01" / "cavity"
_RID = "r001"


@pytest.fixture
def checker(monkeypatch):
    monkeypatch.syspath_prepend(str(_CAVITY))
    return runpy.run_path(str(_CAVITY / "check.py"))


def _field(path, lid="1 0 0", walls="type noSlip;"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "FoamFile { version 2.0; format ascii; class volVectorField; object U; }\n"
        "dimensions [0 1 -1 0 0 0 0];\n"
        "internalField uniform (0 0 0);\n"
        "boundaryField {\n"
        f"movingWall {{ type fixedValue; value uniform ({lid}); }}\n"
        f"fixedWalls {{ {walls} }}\n"
        "frontBack { type empty; }\n}\n",
        encoding="ascii",
    )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _probes(path, checker, times, *, offset=0, swap_coordinates=False):
    positions = list(checker["PROBE_POSITIONS"])
    if swap_coordinates:
        positions[0], positions[1] = positions[1], positions[0]
    header = [f"# Probe {i} ({x} {y} {z})" for i, (x, y, z) in enumerate(positions)]
    vertical = [f"({u} 0 0)" for _, u in checker["VERTICAL_PROFILE"]]
    horizontal = [f"(0 {v} 0)" for _, v in checker["HORIZONTAL_PROFILE"]]
    if offset:
        vertical[0] = f"({checker['VERTICAL_PROFILE'][0][1] + offset:.8g} 0 0)"
    values = " ".join(vertical + horizontal)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header + [f"{time} {values}" for time in times]) + "\n", encoding="ascii")


@pytest.fixture
def retained(tmp_path, checker, request):
    root = tmp_path.resolve()
    case = root / "case"
    case.mkdir()
    run = project.allocate_run(root, "cfd", "case")
    baseline = run_sources.field_baseline(case)
    digest = _field(case / "3982/U")
    probe_name = "postProcessing/cavityProbes/0/U"
    options = getattr(request, "param", {})
    _probes(case / probe_name, checker, options.get("times", ["3950", "3.982e3"]),
            swap_coordinates=options.get("swap_coordinates", False))
    for name in ("system/controlDict", *(f"constant/polyMesh/{name}" for name in run_sources.MESH)):
        path = case / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("retention fixture", encoding="ascii")
    source = run_sources.retain_velocity(case, baseline, context=(root, _RID))
    run["execution_state"] = {"state": "completed"}
    project.save_run(root, run)
    field = root / source["path"] / "3982/U"
    probe = root / source["path"] / probe_name
    report = f"report/{_RID}/velocity-details.json"
    figure = f"report/{_RID}/velocity.png"
    (root / figure).write_bytes(b"section image fixture")
    info = {
        "run_id": _RID,
        "time_directory": "3982",
        "source_kind": "run_output",
        "source_path": source["path"],
        "produced_by_run_verified": True,
        "field": "U",
        "u_sha256": digest,
        "section_axis": "z",
        "section_position_mesh_units": 0.005,
        "figure": figure,
        "figure_sha256": hashlib.sha256((root / figure).read_bytes()).hexdigest(),
    }
    (root / report).write_text(json.dumps(info), encoding="ascii")
    return root, field, probe, report, info


def test_generator_samples_field_writes_at_the_same_30_positions(checker, tmp_path):
    case = tmp_path / "case"
    subprocess.run([sys.executable, str(_CAVITY / "make_case.py"), str(case)], check=True)
    text = (case / "system/controlDict").read_text(encoding="ascii")
    assert "writeControl timeStep; writeInterval 500;" in text
    probes = text.split("cavityProbes", 1)[1]
    assert "writeControl writeTime; writeInterval 1;" in probes
    rows = [f"({x} {y} {z})" for x, y, z in checker["PROBE_POSITIONS"]]
    assert len(rows) == 30
    assert probes.split("probeLocations (\n", 1)[1].split("\n);", 1)[0].splitlines() == rows


def test_same_run_and_time_reports_both_ghia_profiles(checker, retained, capsys):
    root, _, _, report, _ = retained
    _field(root / "case/3982/U", lid="2 0 0")
    assert checker["main"]([str(root), "--run", _RID, "--time", "3982", "--field-report", report, "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["same_run_verified"] and result["passed"]
    assert (result["run_id"], result["field_time"], result["probe_time"]) == (_RID, "3982", "3.982e3")
    assert result["interior_points"] == 30
    assert [len(points) for points in result["profiles"].values()] == [15, 15]
    assert result["max_abs_error_over_lid"] == 0
    assert result["boundary_valid"]


@pytest.mark.parametrize("retained", [{"times": ["3950"]}, {"times": ["3982.00001"]}], indirect=True)
def test_wrong_probe_row_time_cannot_pass(checker, retained, capsys):
    root, _, _, report, _ = retained
    with pytest.raises(SystemExit) as error:
        checker["main"]([str(root), "--run", _RID, "--time", "3982", "--field-report", report])
    assert error.value.code == 1
    assert "probe time does not match field time 3982" in capsys.readouterr().err


@pytest.mark.parametrize("change", [
    {"run_id": "r002"},
    {"time_directory": "3950"},
    {"u_sha256": "0" * 64},
    {"produced_by_run_verified": False},
    {"section_position_mesh_units": 0.004},
])
def test_different_run_time_field_or_plane_cannot_pass(checker, retained, change):
    root, _, _, report, info = retained
    (root / report).write_text(json.dumps(info | change), encoding="ascii")
    with pytest.raises(ValueError, match="Velocity report must"):
        checker["check"](root, rid=_RID, time_name="3982", field_report=report)


@pytest.mark.parametrize("retained", [{"swap_coordinates": True}], indirect=True)
def test_wrong_coordinates_fail_with_the_correct_number_of_vectors(checker, retained):
    root, _, _, report, _ = retained
    with pytest.raises(ValueError, match="coordinates and order"):
        checker["check"](root, rid=_RID, time_name="3982", field_report=report)


def test_changed_archived_probe_cannot_pass(checker, retained):
    root, _, probe, report, _ = retained
    _probes(probe, checker, ["3982"])
    with pytest.raises(ValueError, match="probe source does not match its hash"):
        checker["check"](root, rid=_RID, time_name="3982", field_report=report)


def test_replaced_velocity_image_cannot_pass(checker, retained):
    root, _, _, report, info = retained
    (root / info["figure"]).write_bytes(b"other image")
    with pytest.raises(ValueError, match="image does not match"):
        checker["check"](root, rid=_RID, time_name="3982", field_report=report)


def test_standalone_check_requires_matching_latest_time_and_keeps_wall_and_error_checks(checker, tmp_path):
    root = tmp_path.resolve()
    field = root / "3982/U"
    probe = root / "postProcessing/cavityProbes/0/U"
    _field(field)
    _probes(probe, checker, ["3950"])
    with pytest.raises(ValueError, match="probe time does not match"):
        checker["check"](root)

    _probes(probe, checker, ["3982"], offset=0.05)
    accepted = checker["check"](root)
    assert accepted["passed"] and not accepted["same_run_verified"]
    assert accepted["max_abs_error_over_lid"] == 0.05

    _probes(probe, checker, ["3982"], offset=0.051)
    rejected = checker["check"](root)
    assert not rejected["passed"] and rejected["boundary_valid"]
    assert rejected["max_abs_error_over_lid"] == pytest.approx(0.051)

    _probes(probe, checker, ["3982"])
    _field(field, walls="type slip; value uniform (0 0 0);")
    rejected = checker["check"](root)
    assert not rejected["passed"] and not rejected["boundary_valid"]
