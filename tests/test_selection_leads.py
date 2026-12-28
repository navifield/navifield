import json
import sqlite3

from navifield import capability_benchmark, capability_kb, selection_leads
from navifield.local_cli import main


def test_student_question_reaches_software_sources_in_brief_and_full_route(tmp_path, capsys):
    question = tmp_path / "question.json"
    question.write_text(json.dumps({"original_request": "想用大涡模拟比较襟翼上的压力系数，先选软件。"}), encoding="utf-8")
    for flags in (["--brief"], []):
        assert main(["route", str(question), *flags]) == 0
        output = json.loads(capsys.readouterr().out)
        route = output if flags else output["capability_analysis"]
        lead, = route["selection_leads"]
        assert lead["id"] == "high_lift_wmles_surface_pressure"
        assert lead["matched_by"] == "description"
        assert lead["limitations"] and all(s["locator"] and s["url"] for s in lead["sources"])
        assert route["status"] == "needs_review"
        assert route["coverage"] == "partial"


def test_query_specificity_and_old_catalogue():
    with capability_kb.connect() as db:
        assert not selection_leads.lookup(db, text="检测厂房风压系数 Cp")
        assert not selection_leads.lookup(db, text="关心超声速机翼的表面压力")
        assert not selection_leads.lookup(db, text="two-phase turbulent pipe flow")
        assert not selection_leads.lookup(db, text="I am not researching DNA or DNS")
        leads = selection_leads.lookup(db, text="time-resolved spatter during laser melting")
        assert [row["id"] for row in leads] == ["laser_melt_pool_vof"]
    # Explicit database clients can still read a 2603 catalogue without the new table.
    with sqlite3.connect(":memory:") as db:
        assert selection_leads.lookup(db, targets=["darcy_friction_factor"]) == []


def test_quantity_overlap_does_not_upgrade_route_or_override_conditions():
    target = {"target": "darcy_friction_factor"}
    same_quantity = capability_benchmark.benchmark(target)
    lead, = same_quantity["selection_leads"]
    assert lead["solver"] == "Openpipeflow"
    assert lead["matched_by"] == "quantity_only"
    assert same_quantity["selection_answer"]["status"] == "leads_to_review"
    assert not same_quantity["candidates"] and not same_quantity["requested_target_validated"]
    for mismatch in ({"conditions": {"geometry": "rectangular_duct"}},
                     {"conditions": {"compressibility": "compressible"}},
                     {"solver": "unrelated_solver"}, {"version": "unrelated_version"}):
        assert not capability_benchmark.benchmark({**target, **mismatch})["selection_leads"]
