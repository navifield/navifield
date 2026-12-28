import json
import shutil

import pytest

from navifield.continuation import bind, show
from navifield.continuation_evidence import _time_check
from navifield.evidence_comparison import compare
from navifield.run_evidence import record
from navifield.run_evidence_sources import capture, read_object
from navifield.run_sources import digest


def put(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def test_scalar_time_requires_retained_instant_or_state():
    assert not _time_check("1", {"write_time": "1.000000000"}, {})
    with pytest.raises(ValueError, match="write_time"):
        _time_check("9.500000000", {"write_time": "1.000000000"}, {"state": "steady"})
    assert _time_check("transient peak", {}, {})
    assert _time_check("steady", {"write_time": "1"}, {"state": "transient"})
    assert not _time_check("steady", {"write_time": "1"}, {"state": "steady"})


def setup(root):
    request = {}
    for side, value in (("simulation", 1), ("reference", 1.1)):
        name = side + ".csv"
        (root / name).write_text(f"id,val\n7,{value}\n")
        request[side] = {"path": name, "source": side, "quantity": "strain", "unit": "1",
                         "columns": {"id": "id", "value": "val"}, "location": "gauge", "statistic": "peak",
                         "conditions": {"load_N": 30}}
    request.update(abs_tolerance=0.2, acceptance_basis="independent calibration")
    record = compare(root, None, request)
    target = {"id": "gauge", "object": "plate", "quantity": "strain", "unit": "1", "definition": "strain at the gauge",
              "region": "gauge", "time": "peak", "conditions": {"load_N": 30}}
    req = {"original_request": "Read the gauge and its derived goal", "intents": ["interpretation"],
           "scenario": {"fixture": "clamped"}, "targets": [target, dict(target, id="derived", depends_on=["gauge"])]}
    put(root / "req.json", req)
    spec = {"requirements": "req.json", "links": {"gauge": {"run_id": record["run_id"], "evidence_id": record["id"]}},
            "project_id": read_object(root / ".navifield/project.json")["project_id"]}
    return req, spec


def test_project_bound_and_relocatable(tmp_path):
    req, spec = setup(tmp_path)
    view = bind(tmp_path, spec)
    assert view["targets"][0]["status"] == "verified"
    assert view["targets"][1]["status"] == "unlinked"
    assert view["execution_authorized"] is False
    moved = tmp_path.parent / (tmp_path.name + "-moved")
    shutil.copytree(tmp_path, moved)
    assert show(moved) == view
    with pytest.raises(ValueError, match="project_id"):
        bind(tmp_path, dict(spec, project_id="another"))
    req["targets"][0]["conditions"]["load_N"] = 10
    put(tmp_path / "req.json", req)
    rows = bind(tmp_path, spec)["targets"]
    assert [row["status"] for row in rows] == ["needs_review", "dependency_review"]
    assert all(not row["source_reusable"] for row in rows)


def test_changed_assessment_never_supplies_an_action(tmp_path):
    req, spec = setup(tmp_path)
    row = {"id": "gauge", "target": req["targets"][0], "next_action": {"kind": "clarify"}}
    assessment = {"requirements": req, "selection": {"targets": [row]}}
    put(tmp_path / "assessment.json", assessment)
    spec["assessment"] = "assessment.json"
    bind(tmp_path, spec)
    row["next_action"] = {"kind": "confirm_trial"}
    put(tmp_path / "assessment.json", assessment)
    view = show(tmp_path)
    assert view["assessment_file"]["status"] == "changed"
    assert view["targets"][0]["assessment"]["next_action"] is None
    (tmp_path / "assessment.json").unlink()
    assert show(tmp_path)["targets"][0]["status"] == "verified"
    req["targets"][0]["acceptance"] = "new acceptance criterion"
    put(tmp_path / "req.json", req)
    row = show(tmp_path)["targets"][0]
    assert (row["status"], row["source_reusable"]) == ("reference_changed", True)


@pytest.mark.parametrize("explicit_reference", [False, True])
@pytest.mark.parametrize("remove", [False, True])
def test_simulation_change_precedes_reference_change(tmp_path, explicit_reference, remove):
    _, spec = setup(tmp_path)
    if explicit_reference:
        spec["links"]["gauge"]["reference_file"] = "reference.csv"
    bind(tmp_path, spec)
    for side in ("reference", "simulation"):
        path = tmp_path / (side + ".csv")
        if remove:
            path.unlink()
        else:
            path.write_text("id,val\n7,14\n", encoding="utf-8")
        row = show(tmp_path)["targets"][0]
        if side == "reference":
            assert row["status"] in {"reference_changed", "missing_reference"} and row["source_reusable"]
        else:
            assert row["status"] == "needs_review" and not row["source_reusable"]


@pytest.mark.parametrize("remove", [False, True])
def test_single_value_original_and_reference_change(tmp_path, remove):
    source = tmp_path / "measurement.txt"
    source.write_text("2.0")
    condition = {"state": "steady"}
    run = capture(tmp_path, {"producer": {"program": "fixture", "version": "1", "origin": "test"},
                             "conditions": condition, "input_versions": {}, "files": [
                                 {"role": "output", "path": source.name, "sha256": digest(source)}]})
    ref = {"value": 2.01, "unit": "N", "source": "load cell", "method": "calibration", "abs_tolerance": .02}
    target = {"id": "force", "quantity_id": "force", "definition": "normal force", "unit": "N", "region": "tip"}
    rec = record(tmp_path, run["run_id"], {"plan": {"id": "load", "summary": "Read the load", "conditions": condition,
                       "input_versions": {}, "authorization": {"mode": "existing_data", "reference": "archive"}},
                 "target": target, "sources": run["files"], "readback": {"value": 2, "method": "read", "location": "line 1"},
                 "reference": ref})
    put(tmp_path / "reference.json", ref)
    target.pop("quantity_id")
    put(tmp_path / "req.json", {"original_request": "Read force", "targets": [
        dict(target, object="fixture", quantity="force", time="steady", conditions=condition)]})
    spec = {"requirements": "req.json", "project_id": rec["project_id"],
            "links": {"force": {"run_id": run["run_id"], "evidence_id": rec["id"], "reference_file": "reference.json"}}}
    assert bind(tmp_path, spec)["targets"][0]["status"] == "verified"
    (tmp_path / "reference.json").unlink()
    assert show(tmp_path)["targets"][0]["source_reusable"]
    if remove:
        source.unlink()
    else:
        source.write_text("5.0")
    row = show(tmp_path)["targets"][0]
    assert row["status"] == "needs_review" and not row["source_reusable"]
    (tmp_path / run["files"][0]["path"]).write_text("archive damage")
    row = show(tmp_path)["targets"][0]
    assert row["status"] == "integrity_error" and not row["source_reusable"]
