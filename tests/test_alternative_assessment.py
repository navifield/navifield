import json
from copy import deepcopy
from pathlib import Path

from navifield.run_sources import digest

import pytest

from navifield.alternative_assessment import DIMENSIONS, assess
from navifield.alternative_report import markdown
from navifield.local_cli import main


QUESTION = {"original_request": "Compare the reported extension and energy in Fig. 2.",
            "intents": ["selection"],
            "sources": [{"id": "memo", "path": "records.csv", "locator": "column L"}],
            "targets": [{"id": "a", "quantity": "specimen_elongation", "unit": "mm"},
                        {"id": "b", "quantity": "work_under_unloading", "unit": "mJ"}],
            "original_methods": [{"id": "m", "target_ids": ["a"], "category": "readout",
                                  "description": "Gauge extension", "disclosure": "disclosed",
                                  "evidence": [{"source_id": "memo"}]}]}
HANDOFF = {"kind": "read_existing", "source_id": "memo", "operation": "Read L in mm",
           "inputs": "records.csv and gauge position", "output": "gauge trace", "acceptance": "compare the gauge IDs",
           "checks": {k: {"status": "unknown", "detail": "Check the lab log."} for k in DIMENSIONS}}


def _proposal(req, handoff, base=Path(".")):
    row = assess(req, {}, base=base)["selection"]["targets"][0]
    return {"a": {"binding": row["binding"], "benchmark": {}, "handoff": handoff}}


def test_partial_handoff_source_binding_and_unresolved_targets(tmp_path):
    (tmp_path / "records.csv").write_text("L\n1\n")
    proposals = _proposal(QUESTION, HANDOFF, tmp_path)
    result = assess(QUESTION, proposals, ["quantity=elongation", "method=displacement"], tmp_path)
    a, b = result["selection"]["targets"]
    assert a["methods"] == ["m"] and b["methods"] == []
    assert a["next_action"]["kind"] == "read_existing" and b["next_action"]["kind"] == "clarify"
    assert not result["execution_authorized"] and not result["requested_target_validated"]
    assert [x["kind"] for x in result["searches"]] == ["original", "quantity", "method"]
    page = markdown(result)
    assert all(s in page for s in ("Gauge extension", "records.csv", "column L", "Read L in mm", "work_under_unloading"))
    changed = deepcopy(QUESTION)
    changed["targets"][0]["unit"] = "m"
    with pytest.raises(ValueError, match="binding"):
        assess(changed, proposals, base=tmp_path)


def test_readout_checks_and_miss_cannot_be_promoted(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        assess(QUESTION, _proposal(QUESTION, HANDOFF, tmp_path), base=tmp_path)
    (tmp_path / "records.csv").write_text("L\n1\n")
    for handoff, error in [(dict(HANDOFF, checks={}), "review definition"),
                           (dict(HANDOFF, kind="confirm_trial"), "trial plan"),
                           (dict(HANDOFF, kind="develop", gap_step="parse"), "scoped")]:
        with pytest.raises(ValueError, match=error):
            assess(QUESTION, _proposal(QUESTION, handoff, tmp_path), base=tmp_path)


def test_scoped_gap_and_trial_plan_are_separate_actions(tmp_path):
    (tmp_path / "records.csv").write_text("L\n1\n")
    req = deepcopy(QUESTION)
    req["intents"].append("trial")
    req["targets"][0].update(definition="axial distance", region="probe", time="static", object="sample")
    route = dict(solver="Example", model="rods", version="1")
    p = _proposal(req, dict(HANDOFF, kind="develop", gap_step="export"), tmp_path)["a"]
    (tmp_path / "adapter.txt").write_text("adapter inventory")
    p["source_sha256"] = {"adapter.txt": digest(tmp_path / "adapter.txt")}
    p["requested_role"] = "solver"
    p["route_roles"] = [dict(route, role="solver")]
    p["benchmark"]["project_gaps"] = [dict(route=route, step="export", layer="navifield_integration",
        source={"path": "adapter.txt", "locator": "format list"}, category="implementation_gap",
        claim="adapter lacks L channel", scope="adapter v1", observed_result="export contains only F",
        required_work="add field L", acceptance_checks=["check known elongation"])]
    assert assess(req, {"a": p}, base=tmp_path)["selection"]["targets"][0]["next_action"]["kind"] == "develop"
    p["handoff"] = dict(HANDOFF, kind="confirm_trial",
        checks={k: {"status": "aligned", "detail": "Compared with the reference case."} for k in DIMENSIONS})
    p["benchmark"]["external_routes"] = [dict(route, implementation="configured", applicability="elastic rods",
        reduction=["subtract probe positions"], native_quantities=["position"], required_inputs=["mesh"],
        evidence=[dict(href="https://example.org/rod", locator="section 2", scope="probe displacement", claim="outputs position")])]
    # An outstanding implementation gap in this route must be resolved before trying the case.
    with pytest.raises(ValueError, match="trial plan"):
        assess(req, {"a": p}, base=tmp_path)
    p["benchmark"]["project_gaps"][0].update(category="validation_reference", claim="obtain check", required_work="inspect reference")
    result = assess(req, {"a": p}, base=tmp_path)
    assert result["selection"]["targets"][0]["next_action"]["kind"] == "confirm_trial"
    assert not result["execution_authorized"]


@pytest.mark.parametrize(("text", "expected"), [
    ("我想看两个机翼截面的压力", "表面压力"), ("机翼上表面测点的静压", "表面压力"),
    ("光滑圆管沿程阻力因子", "摩擦因子"), ("比较设备内的静压", None),
    ("超声速机翼压力", None)])
def test_broader_lookup_preserves_original_and_assigns_no_quantity(text, expected):
    result = assess({"original_request": text}, {})
    assert result["requirements"]["original_request"] == text and not result["selection"]["targets"]
    leads = result["searches"][0]["result"].get("selection_leads", [])
    if expected:
        assert leads[0]["matched_by"] == "terminology_lead" and not leads[0]["matched_targets"]
        assert leads[0]["search_changes"][0]["searched"] == expected
    else:
        assert not leads


def test_cli_outputs_and_invalid_inputs(tmp_path, capsys):
    out, page = tmp_path / "result.json", tmp_path / "page.md"
    assert main(["assess", "alternative", "--text", "Figure 2", "--output", str(out), "--markdown", str(page)]) == 0
    assert json.loads(out.read_text("utf8")) == json.loads(capsys.readouterr().out)
    assert "Figure 2" in page.read_text("utf8")
    for args in (["--text", "Fig", "--search", "bad=x"], [str(out), "--markdown", str(out)]):
        assert main(["assess", "alternative", *args]) == 2


def test_local_case_can_be_proposed_without_running_or_publishing_it(tmp_path):
    script = tmp_path / "lab.py"
    script.write_text("raise RuntimeError('must never execute')\n", encoding="utf8")
    req = deepcopy(QUESTION)
    req["sources"] = [{"id": "memo", "path": "lab.py", "locator": "output at line 1"}]
    req["intents"].append("trial")
    req["targets"][0].update(definition="axial extension", object="bar", time="steady", region="gauge")
    handoff = dict(HANDOFF, kind="confirm_trial", checks={k: {"status": "aligned", "detail": "See lab notes."}
                                                        for k in DIMENSIONS})
    proposal = _proposal(req, handoff, tmp_path)["a"]
    route = {"solver": "local script", "version": "revision 2", "model": "elastic bar"}
    proposal.update(requested_role="solver", route_roles=[dict(route, role="solver")])
    proposal["benchmark"]["external_routes"] = [
        dict(route, implementation="configured", applicability="linear rods", native_quantities=["extension"],
             required_inputs=["force and stiffness"], reduction=["read extension at the gauge"],
             evidence=[dict(path="lab.py", locator="line 1", scope="source inspection", claim="fixture declaration")])]
    report = assess(req, {"a": proposal}, base=tmp_path)
    a = report["selection"]["targets"][0]
    assert a["answered"] and a["next_action"]["kind"] == "confirm_trial"
    assert a["selection_answer"]["routes"][0]["sources"][0]["path"] == "lab.py"
    assert not report["execution_authorized"] and not report["requested_target_validated"]
    script.unlink()
    with pytest.raises(ValueError, match="binding"):
        assess(req, {"a": proposal}, base=tmp_path)


def test_project_converter_gap_has_its_own_scope(tmp_path):
    (tmp_path / "records.csv").write_text("L\n1\n")
    (tmp_path / "formats.txt").write_text("export format 1")
    proposal = _proposal(QUESTION, dict(HANDOFF, kind="develop", gap_step="read"), tmp_path)["a"]
    proposal["benchmark"]["project_gaps"] = [
        dict(route={"model": "converter", "solver": "lab script"}, layer="project_tool", step="read",
             source={"path": "formats.txt", "locator": "export formats"}, category="implementation_gap",
             scope="format 2", claim="local converter accepts format 1 only", observed_result="reject format 2",
             required_work="add format 2", acceptance_checks=["read archived specimen"])]
    proposal["source_sha256"] = {"formats.txt": digest(tmp_path / "formats.txt")}
    report = assess(QUESTION, {"a": proposal}, base=tmp_path)
    assert report["selection"]["targets"][0]["next_action"]["gap"]["layer"] == "project_tool"
    assert "项目声明待核" not in markdown(report)
    (tmp_path / "formats.txt").write_text("format 2 now supported")
    with pytest.raises(ValueError, match="source_sha256"):
        assess(QUESTION, {"a": proposal}, base=tmp_path)
    (tmp_path / "formats.txt").unlink()
    with pytest.raises(ValueError, match="does not exist"):
        assess(QUESTION, {"a": proposal}, base=tmp_path)


def test_filled_record_regenerates_review_from_current_targets():
    record = assess({"original_request": QUESTION["original_request"]}, {})["requirements"]
    record.update(QUESTION, scenario={"material": "steel"})
    assert "targets" in record["review"]["missing_fields"]
    result = assess(record, {})["requirements"]
    assert {"intents", "scenario", "targets"}.isdisjoint(result["review"]["missing_fields"])

def test_bound_sources_methods_and_independent_targets(tmp_path):
    req = deepcopy(QUESTION)
    req["sources"].append({"id": "work", "path": "work.csv", "locator": "column W"})
    req["targets"][1]["evidence"] = [{"source_id": "work"}]
    (tmp_path / "records.csv").write_text("L\n1\n")
    (tmp_path / "work.csv").write_text("W\n5\n")
    first = assess(req, {}, base=tmp_path)["selection"]["targets"]
    prop = _proposal(req, HANDOFF, tmp_path)
    a, b = first
    assert a["evidence_files"] == {"records.csv": digest(tmp_path / "records.csv")}
    assert b["evidence_files"] == {"work.csv": digest(tmp_path / "work.csv")}
    (tmp_path / "work.csv").write_text("W\n6\n")
    next_rows = assess(req, prop, base=tmp_path)["selection"]["targets"]
    assert next_rows[0]["binding"] == a["binding"] and next_rows[1]["binding"] != b["binding"]
    req["original_methods"][0]["description"] = "Corrected gauge method"
    with pytest.raises(ValueError, match="binding"):
        assess(req, prop, base=tmp_path)
    prop = _proposal(req, HANDOFF, tmp_path)
    (tmp_path / "records.csv").write_text("L\n2\n")
    with pytest.raises(ValueError, match="binding"):
        assess(req, prop, base=tmp_path)
    new = _proposal(req, HANDOFF, tmp_path)
    assert new["a"]["binding"] != prop["a"]["binding"]
    assert assess(req, new, base=tmp_path)["selection"]["targets"][0]["next_action"]["kind"] == "read_existing"
    (tmp_path / "records.csv").unlink()
    no_data = _proposal(req, HANDOFF, tmp_path)
    with pytest.raises(ValueError, match="does not exist"):
        assess(req, no_data, base=tmp_path)


def test_reopen_error_replaces_working_output_and_keeps_archived_copy(tmp_path):
    from shutil import copyfile
    import os
    import subprocess
    import sys
    import navifield

    project = tmp_path / "project"
    project.mkdir()
    (project / "records.csv").write_text("L\n1\n")
    (project / "req.json").write_text(json.dumps(QUESTION), encoding="utf8")
    (project / "p.json").write_text(json.dumps(_proposal(QUESTION, HANDOFF, project)), encoding="utf8")
    cmd = [sys.executable, "-m", "navifield.local_cli", "assess", "alternative", "req.json",
           "--proposals", "p.json", "--output", "latest.json", "--markdown", "latest.md"]
    env = dict(os.environ, PYTHONPATH=str(Path(navifield.__file__).resolve().parent.parent))
    valid = subprocess.run(cmd, cwd=project, env=env, capture_output=True)
    assert valid.returncode == 0
    copyfile(project / "latest.json", project / "archived.json")
    (project / "records.csv").write_text("L\n2\n")
    stale = subprocess.run(cmd, cwd=project, env=env, capture_output=True)
    assert stale.returncode == 2
    assert json.loads((project / "latest.json").read_text("utf8"))["status"] == "invalid_input"
    assert "Assessment failed" in (project / "latest.md").read_text("utf8")
    history = json.loads((project / "archived.json").read_text("utf8"))
    assert history["selection"]["targets"][0]["next_action"]["kind"] == "read_existing"
    assert history["execution_authorized"] is history["requested_target_validated"] is False
