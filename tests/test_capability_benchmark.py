import pytest

from navifield.capability_benchmark import benchmark


def test_pressure_drop_reverse_lookup_keeps_failed_run_in_scope():
    result = benchmark({
        "target": "压降",
        "solver": "openfoam_opencfd",
        "version": "v2606",
        "mechanisms": ["flow"],
        "conditions": {"operation": "steady", "flow_domain": "free_fluid"},
        "inputs": ["geometry"],
    })
    assert result["status"] == "catalogue_matches"
    assert result["catalogue_targets"] == ["pressure_drop"]
    target = next(c for c in result["candidates"] if c["source_kind"] == "target")
    assert target["solver"] == "openfoam_opencfd" and target["version"] == "v2606"
    path = target["reverse_path"]
    assert path["target"] == "pressure_drop"
    assert path["reduction"][-1]["to"] == "pressure_drop"
    assert any(field["id"] == "kinematic_pressure" for field in path["native_quantity"])
    assert "geometry" in path["required_inputs"] and "geometry" not in target["missing_inputs"]
    assert "pressure_stations" in target["missing_inputs"]
    assert {c["model"] for c in result["candidates"] if c["source_kind"] == "target"} == {target["model"]}

    chain = next(c for c in result["candidates"] if c["model"] == "forced_duct_pressure_drop")
    chain_path = chain["reverse_path"]
    assert chain_path["reduction"][-1]["id"] == "ordered_delta_p"
    assert any(field["step"] == "steady_internal_flow" for field in chain_path["native_quantity"])
    layers = chain["evidence"]
    assert set(layers) == {"solver_documentation", "navifield_integration", "workstation_run", "target_reference"}
    assert layers["solver_documentation"]["sources"]
    assert layers["navifield_integration"]["status"] == "not_available"
    native, = layers["workstation_run"]["sources"]
    assert native["native_status"] == "native_readback_residual_criterion_not_met"
    assert native["experiment_validation"] == "NOT_APPLICABLE"
    assert layers["target_reference"]["status"] == "reference_candidate_only"
    assert result["requested_target_validated"] is False
    assert result["implementation_gaps"] == []


def test_model_and_direct_capability_have_independent_evidence():
    req = {"target": "displacement", "solver": "calculix", "version": "2.22"}
    result = benchmark(req)
    model = next(c for c in result["candidates"] if c["model"] == "isotropic_linear_static")
    assert model["source_kind"] == "model"
    assert model["reverse_path"]["native_quantity"]
    assert model["environment_status"] == "not_checked"
    cap = next(c for c in result["candidates"] if c.get("capability_id") == "calculix.linear_static")
    assert cap["evidence"]["workstation_run"]["sources"][0]["href"].endswith("/beam/README.md")
    assert cap["evidence"]["target_reference"]["status"] == "reference_candidate_only"
    assert result["requested_target_validated"] is False
    assert benchmark(dict(req, version="0.0"))["candidates"] == []


@pytest.mark.parametrize("target,capability_id,example", [
    ("displacement", "dolfinx.linear_elasticity", "pressurised-cylinder"),
    ("linear_solution", "dolfinx.linear_problem_superlu_dist_api", "pressurised-cylinder"),
    ("velocity", "openfoam_opencfd.steady_incompressible", "pipe"),
])
def test_direct_public_catalogue_paths_keep_their_evidence_links(target, capability_id, example):
    result = benchmark({"target": target, "solver": capability_id.partition(".")[0]})
    entry = next(c for c in result["candidates"] if c.get("capability_id") == capability_id)
    source = entry["evidence"]["workstation_run"]["sources"][0]
    assert source["href"] == f"https://github.com/navifield/navifield/blob/main/examples/cli-v01/{example}/README.md"
    assert result["requested_target_validated"] is False
    if example == "pipe":
        integrations = entry["evidence"]["navifield_integration"]["sources"]
        assert any((item["href"] or "").endswith("/t3-incompressible-steady/template.json") for item in integrations)


def test_withheld_workstation_path_has_no_public_link():
    result = benchmark({"target": "displacement", "solver": "calculix"})
    entry = next(c for c in result["candidates"] if c.get("capability_id") == "calculix.neo_hooke_nearly_incompressible")
    source = entry["evidence"]["workstation_run"]["sources"][0]
    assert source["href"] is None
    assert entry["evidence"]["workstation_run"]["status"] == "catalogue_record_only"


def test_heat_duty_keeps_independent_readout_and_reports_partial_inputs():
    result = benchmark({"target": "heat_duty", "inputs": ["mass_flow_in"]})
    option, = result["readout_options"]
    assert option["method"]["id"] == "single_stream_measured_enthalpy_balance"
    enthalpy = next(r for r in option["available_routes"] if r["route"] == "enthalpy_balance")
    assert "specific_enthalpy_out" in enthalpy["missing"] and "mass_flow_in" not in enthalpy["missing"]
    assert option["data_status"] == "needs_input"
    assert option["requested_target_validated"] is False


def test_custom_work_is_bound_to_a_named_route_and_supported_conditions():
    request = {"target": "wall_temperature", "solver": "dolfinx", "mechanisms": ["conduction"]}
    assert benchmark(request)["implementation_gaps"] == []
    result = benchmark(dict(request, conditions={"thermal_mode": "solid_only", "operation": "steady"}))
    gap, = result["implementation_gaps"]
    assert gap["status"] == "catalogued_custom_step"
    assert gap["target"] == "wall_temperature" and gap["solver"] == "dolfinx"
    assert gap["required_work"] and gap["checks"] and gap["catalogue_href"]
    assert result["candidates"][0]["missing_inputs"]
    conflict = benchmark(dict(request, conditions={"thermal_mode": "resolved_cht"}))
    assert conflict["implementation_gaps"] == []


def test_primary_reference_without_a_route_remains_a_reference_candidate():
    result = benchmark({"target": "electrical_resistance", "solver": "unindexed_solver"})
    assert result["status"] == "catalogue_unresolved" and result["candidates"] == []
    reference, = result["reference_candidates"]
    assert reference["doi"] and reference["href"] and reference["locator"]
    assert reference["software_version"] is None
    assert reference["status"] == "reference_candidate_only"


def test_unknowns_and_submitted_evidence_are_not_implementation_gaps():
    req = {"target": "unindexed observable"}
    empty = benchmark(req)
    assert empty["status"] == "catalogue_unresolved"
    assert empty["candidates"] == empty["implementation_gaps"] == []
    evidence = {"href": "https://example.org/manual", "scope": "Claims a target-specific output.",
                "solver": "unknown_solver", "locator": "section 2"}
    pending = benchmark(dict(req, external_evidence=[evidence]))
    assert pending["status"] == "pending_verification"
    assert pending["external_evidence"] == [dict(evidence, status="pending_verification")]
    assert pending["candidates"] == pending["implementation_gaps"] == []
    assert pending["requested_target_validated"] is False


def _submitted_route():
    return {
        "solver": "Example solver",
        "version": None,
        "model": "A finite element formulation",
        "implementation": "configured",
        "reduction": ["Integrate normal flux over the specified boundary and time window."],
        "native_quantities": ["Normal boundary flux [W/m²]"],
        "required_inputs": ["Boundary IDs and directed normals", "Time window [s]"],
        "conditions": {"operation": "transient"},
        "evidence": [{
            "href": "https://example.org/manual",
            "scope": "Only the pointwise boundary output is claimed by the source.",
            "locator": "Section 5.1",
            "claim": "The solver exposes a signed normal flux at boundary quadrature points.",
        }],
    }


def test_submitted_route_preserves_backwards_path_without_upgrading_evidence():
    raw = _submitted_route()
    result = benchmark({"target": "unindexed integral", "conditions": {"operation": "steady"},
                        "external_routes": [raw], "related_quantities": ["heat_flux"]})
    assert result["status"] == "pending_verification"
    assert result["candidates"] == result["implementation_gaps"] == []
    route, = result["external_candidates"]
    assert route["status"] == "pending_verification"
    assert route["solver"] == raw["solver"] and route["version"] is None
    assert route["reverse_path"] == {
        "target": "unindexed integral", "reduction": raw["reduction"],
        "native_quantity": raw["native_quantities"], "model": raw["model"],
        "required_inputs": raw["required_inputs"],
    }
    assert route["condition_conflicts"] == {"operation": {"requested": "steady", "declared": "transient"}}
    assert route["environment_status"] == "not_checked"
    assert route["requested_target_validated"] is result["requested_target_validated"] is False
    layers = route["evidence"]
    assert layers["solver_documentation"]["status"] == "pending_verification"
    assert layers["solver_documentation"]["sources"] == [dict(raw["evidence"][0], status="pending_verification")]
    for layer in ("navifield_integration", "workstation_run", "target_reference"):
        assert layers[layer] == {"status": "not_available", "sources": []}
    lead, = result["related_quantity_results"]
    assert lead["quantity"] == "heat_flux" and lead["candidates"]
    assert lead["relationship_to_requested_target"] == "unverified"


def test_related_match_alone_leaves_unknown_primary_target_unresolved():
    result = benchmark({"target": "unindexed quantity", "related_quantities": ["pressure_drop"]})
    assert result["status"] == "catalogue_unresolved"
    assert result["candidates"] == result["external_candidates"] == result["implementation_gaps"] == []
    lead, = result["related_quantity_results"]
    assert lead["status"] == "catalogue_matches" and lead["candidates"]
    assert all(candidate["reverse_path"]["target"] == "pressure_drop" for candidate in lead["candidates"])


def test_submitted_route_does_not_change_catalogue_matches():
    original = benchmark({"target": "pressure_drop"})
    result = benchmark({"target": "pressure_drop", "external_routes": [_submitted_route()]})
    assert result["status"] == original["status"] == "catalogue_matches"
    assert result["candidates"] == original["candidates"]
    assert result["reference_candidates"] == original["reference_candidates"]
    assert result["implementation_gaps"] == original["implementation_gaps"]
    assert result["external_candidates"][0]["status"] == "pending_verification"


def _project_observation():
    return {
        "route": {"solver": "Example solver", "version": "1.2", "model": "Module"},
        "step": "Report signed boundary flux",
        "layer": "workstation_run",
        "source": {"path": "artifacts/example-run.json", "locator": "/reported"},
        "claim": "The log records an exit status and one sampled field.",
        "scope": "Single selected surface",
        "conditions": {"operation": "steady"},
        "observable": "Pointwise flux [W/m²] on surface A at terminal iteration",
        "limitations": ["Surface integral and external comparison remain unreviewed."],
        "observed_result": "The example log reports pointwise values only.",
        "consumes": ["Selected surface", "Temperature field [K]"],
        "produces": ["Signed flux [W/m²]"],
    }


def test_project_observations_remain_scoped_declarations_independent_of_catalogue():
    request = {"target": "pressure_drop", "conditions": {"operation": "transient"}}
    original = benchmark(request)
    native = _project_observation()
    reference = dict(native, layer="target_reference", source={
        "href": "https://example.org/comparison", "locator": "Table 5",
    }, claim="A paper reports a separate definition under stated conditions.")
    result = benchmark(dict(request, project_evidence=[native, reference]))
    assert result["candidates"] == original["candidates"]
    assert result["status"] == original["status"] == "catalogue_matches"
    assert result["reference_candidates"] == original["reference_candidates"]
    assert result["requested_target_validated"] is False
    assert result["project_evidence"] == [dict(
        observation, status="pending_verification", target="pressure_drop",
        condition_conflicts={"operation": {"requested": "transient", "declared": "steady"}},
    ) for observation in (native, reference)]


@pytest.mark.parametrize("category", ["implementation_gap", "missing_input", "environment", "validation_reference"])
def test_submitted_gap_preserves_requested_work_and_category_without_upgrading_to_catalogued_gap(category):
    project = dict(_project_observation(), category=category,
                   required_work="Obtain the missing readout specification or implementation.",
                   acceptance_checks=["Read a signed integral on a surface of known flux."])
    result = benchmark({"target": "unindexed integral", "project_gaps": [project]})
    assert result["status"] == "pending_verification"
    assert result["candidates"] == result["implementation_gaps"] == result["project_evidence"] == []
    assert result["project_gaps"] == [dict(
        project, status="pending_verification", target="unindexed integral", condition_conflicts={},
    )]


@pytest.mark.parametrize("entry", [
    [], {}, {"target": "  "}, {"target": "stress", "conditions": {"operation": ["steady"]}},
    {"target": "stress", "external_evidence": [{"href": "file:///case", "scope": "local file"}]},
    {"target": "stress", "external_evidence": [{"href": "https://example.org"}]},
    {"target": "stress", "external_evidence": [
        {"href": "https://example.org", "scope": "unsupported", "status": "verified"}
    ]},
    {"target": "stress", "external_routes": [_submitted_route() | {"native_quantities": []}]},
    {"target": "stress", "external_routes": [_submitted_route() | {"evidence": []}]},
    {"target": "stress", "external_routes": [_submitted_route() | {"requested_target_validated": True}]},
    {"target": "stress", "external_routes": [_submitted_route() | {"evidence": [
        {"href": "file:///local", "locator": "section", "scope": "scope", "claim": "claim"}
    ]}]},
    {"target": "stress", "related_quantities": "pressure_drop"},
    {"target": "stress", "project_evidence": [_project_observation() | {"requested_target_validated": True}]},
    {"target": "stress", "project_evidence": [_project_observation() | {"target": "displacement"}]},
    {"target": "stress", "project_evidence": [_project_observation() | {"source": {"path": "some-path"}}]},
    {"target": "stress", "project_evidence": [_project_observation() | {"source": {
        "path": "some-path", "href": "https://example.org", "locator": "line 1",
    }}]},
    {"target": "stress", "project_gaps": [
        {key: value for key, value in _project_observation().items() if key != "observed_result"}
        | {"category": "implementation_gap", "required_work": "Check", "acceptance_checks": ["check"]}
    ]},
])
def test_input_errors(entry):
    with pytest.raises(ValueError):
        benchmark(entry)
