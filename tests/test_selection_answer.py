from navifield.capability_benchmark import benchmark
from navifield.selection_answer import selection_answer


TARGET = "microlens_caustic_crossing_duration"
BOOK = {"href": "https://example.org/lensing", "locator": "Moving lens, §3"}
ROUTE = {
    "solver": "ExampleLens", "version": "2.1", "model": "binary_lens",
    "implementation": "Client proposed a numerical light-curve model.",
    "conditions": {"source": "extended"}, "applicability": "Finite circular source",
    "native_quantities": ["time-resolved magnification"],
    "required_inputs": ["source radius", "trajectory"],
    "reduction": ["Apply the same caustic contact criterion at entry and exit."],
    "evidence": [dict(BOOK, scope="Finite circular source", claim="Produces a sampled light curve.")],
}
GAP = {
    "route": {"solver": "ExampleLens", "version": "2.1", "model": "binary_lens"},
    "category": "validation_reference", "layer": "target_reference",
    "scope": "Exposure-integrated crossing time", "source": BOOK,
    "step": "Compare event duration", "claim": "No matched reference in the selected example.",
    "observed_result": "Selected sample has unsynchronised timestamps.",
    "required_work": "Obtain calibrated timestamps.",
    "acceptance_checks": ["Compare the same two contacts on the same clock."],
}


def answer(**items):
    return selection_answer(benchmark(dict(target=TARGET, **items)))


def test_links_or_related_results_do_not_finish_selection():
    res = answer(external_evidence=[dict(BOOK, scope="Mentions lensing")],
                 related_quantities=["pressure_drop"])
    assert res["status"] == "needs_selection" and res["routes"] == []
    assert "来源" in res["message"] and "目标" in res["message"]
    assert answer()["status"] == "needs_selection"


def test_submitted_route_and_reference_gap_stay_attributed_and_scoped():
    res = answer(external_routes=[ROUTE], project_gaps=[GAP])
    assert res["status"] == "candidates_to_review" and "ExampleLens" in res["message"]
    candidate, = res["routes"]
    assert candidate["origin"] == "client" and candidate["version"] == ROUTE["version"]
    assert candidate["scope"] == ROUTE["applicability"] and candidate["sources"][0]["href"] == BOOK["href"]
    assert candidate["required_inputs"] == ROUTE["required_inputs"]
    gap, = res["gaps"]
    assert gap["origin"] == "client" and gap["category"] == "validation_reference"
    assert gap["required_work"] == GAP["required_work"] and gap["source"] == BOOK


def test_conflicting_and_incomplete_submissions_do_not_become_options():
    incomplete = dict(ROUTE, reduction=[], required_inputs=[], conditions={})
    incomplete.pop("applicability")
    assert answer(external_routes=[incomplete])["status"] == "needs_selection"
    res = answer(conditions={"source": "point"}, external_routes=[ROUTE])
    assert res["status"] == "condition_conflict" and "冲突" in res["message"]
    assert res["routes"][0]["condition_conflicts"]["source"] == {"requested": "point", "declared": "extended"}
    valid = dict(ROUTE, solver="PointLens", conditions={"source": "point"}, applicability="Point source")
    mixed = answer(conditions={"source": "point"}, external_routes=[ROUTE, valid])
    assert mixed["status"] == "candidates_to_review"
    assert "PointLens" in mixed["message"] and "ExampleLens" not in mixed["message"]


def test_project_only_claim_needs_a_specific_scope_to_report_an_implementation_limit():
    assert answer(project_gaps=[GAP])["status"] == "needs_selection"
    limit = dict(GAP, category="implementation_gap", layer="solver_documentation",
                 claim="This version models a static lens.", scope="Only the v2.1 moving-source tutorial")
    res = answer(project_gaps=[limit])
    assert res["status"] == "scoped_gap" and "ExampleLens" in res["message"]
    assert res["gaps"][0]["scope"] == limit["scope"]
    assert answer(project_gaps=[dict(limit, conditions={"source": "point"})],
                  conditions={"source": "extended"})["status"] == "condition_conflict"


def test_versioned_catalogue_route_and_separate_lead():
    lead = dict(solver="SourceSampler", scope="Finite-size source spectrum only",
                limitations=["No moving-lens model"], sources=[BOOK])
    result = benchmark({"target": TARGET})
    res = selection_answer(dict(result, selection_leads=[lead]))
    assert res["status"] == "leads_to_review" and "SourceSampler" in res["message"]
    assert res["leads"][0]["limitations"] == lead["limitations"]
    catalog = selection_answer(benchmark(dict(target="displacement", solver="calculix", version="2.22")))
    assert catalog["status"] == "candidates_to_review"
    candidates = [row for row in catalog["routes"] if row["origin"] == "catalogue"]
    assert candidates and all(row["sources"] for row in candidates if row["status"] == "candidate")


def test_catalogued_mesh_step_and_existing_data_method_have_distinct_outcomes():
    mesh = selection_answer(benchmark(dict(target="pressure_drop", solver="gmsh")))
    assert mesh["status"] == "leads_to_review" and mesh["routes"] == []
    assert mesh["leads"][0]["solver"] == "gmsh" and mesh["leads"][0]["role"] == "supporting_role"
    measured = selection_answer(benchmark(dict(target="heat_duty", solver="unindexed_solver")))
    assert measured["status"] == "readout_to_review" and measured["routes"] == []
    assert "single_stream_measured_enthalpy_balance" in measured["readout_methods"]
