"""Read-only reverse lookup of engineering quantities in the public catalogue."""

import json
from contextlib import closing
from urllib.parse import urlsplit

from . import capability_kb, device_chains, model_selection, paper_cases, target_selection


REPO = "https://github.com/navifield/navifield/blob/main/"
CATALOGUE = "https://github.com/navifield/navifield/tree/main/navifield/capability_data"
LAYERS = {
    "solver_documentation": "documentation",
    "navifield_integration": "integration",
    "workstation_run": "workstation",
    "target_reference": "reference",
}
PROJECT_GAP_CATEGORIES = {"implementation_gap", "missing_input", "environment", "validation_reference"}
PUBLIC_PATHS = {
    # Public catalogues can already name the published file. Keep a strict
    # allowlist so private source paths never turn into repository URLs.
    "examples/cli-v01/beam/README.md": "examples/cli-v01/beam/README.md",
    "examples/cli-v01/pipe/README.md": "examples/cli-v01/pipe/README.md",
    "examples/cli-v01/pressurised-cylinder/README.md": "examples/cli-v01/pressurised-cylinder/README.md",
    "navifield/templates/t3-incompressible-steady/template.json":
        "navifield/templates/t3-incompressible-steady/template.json",
    "backend/agent_engine/templates/t3-incompressible-steady/template.json":
        "navifield/templates/t3-incompressible-steady/template.json",
    "backend/agent_engine/templates/t3-incompressible-steady/benchmark-reference.json":
        "navifield/templates/t3-incompressible-steady/benchmark-reference.json",
    "tools/mesh_convert.py": "tools/mesh_convert.py",
}
RELOCATED_EVIDENCE = {
    ("calculix.linear_static", "packaging/cli-v01/README.md"): "examples/cli-v01/beam/README.md",
    ("calculix.linear_static", "START_HERE.md"): "examples/cli-v01/beam/README.md",
    # The public pipe record covers the pipe result within the wider legacy scope.
    ("openfoam_opencfd.steady_incompressible", "START_HERE.md"):
        "navifield/templates/t3-incompressible-steady/benchmark-reference.json",
}


def _public_url(value):
    if not isinstance(value, str) or any(ch.isspace() or ord(ch) < 32 for ch in value):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme in ("http", "https") and bool(url.hostname)
                and url.username is None and url.password is None
                and "\\" not in url.netloc and (url.port is None or url.port > 0))
    except ValueError:
        return False


def _request(request):
    fields = {"target", "mechanisms", "conditions", "solver", "version", "inputs",
              "external_evidence", "external_routes", "related_quantities",
              "project_evidence", "project_gaps"}
    if not isinstance(request, dict) or request.keys() - fields:
        raise ValueError("Expected a benchmark object with target and supported optional fields")
    model_selection._text_fields(request, ("target",))
    context = dict(target=request["target"].strip())
    for key in ("mechanisms", "inputs"):
        context[key] = model_selection._tokens(request.get(key, []), empty=True)
    for key in ("solver", "version"):
        context[key] = model_selection._identifier(request[key]) if key in request else None
    conditions = request.get("conditions", {})
    if not isinstance(conditions, dict):
        raise ValueError("conditions must map a key to one explicit value")
    context["conditions"] = {
        model_selection._identifier(k): model_selection._identifier(v)
        for k, v in conditions.items()
    }
    entries = request.get("external_evidence", [])
    if not isinstance(entries, list):
        raise ValueError("external_evidence must be a list")
    external = []
    for entry in entries:
        model_selection._text_fields(entry, ("href", "scope"))
        if entry.keys() - {"href", "scope", "solver", "version", "locator"} or not _public_url(entry["href"]):
            raise ValueError("External evidence requires an HTTP(S) href, scope and optional solver, version or locator")
        model_selection._text_fields(entry, entry.keys())
        external.append(dict(entry, status="pending_verification"))
    routes = request.get("external_routes", [])
    if not isinstance(routes, list):
        raise ValueError("external_routes must be a list")
    related = _text_list(request.get("related_quantities", []), "related_quantities")
    project = _project_findings(request, context)
    return context, external, [_external_candidate(route, context) for route in routes], related, project


def _text_list(items, field):
    if not isinstance(items, list) or any(not isinstance(s, str) or not s.strip() for s in items):
        raise ValueError(f"{field} must be a list of non-empty strings")
    return [item.strip() for item in items]


def _declared_conditions(conditions, field):
    if not isinstance(conditions, dict) or any(
        not isinstance(key, str) or not key.strip() or not isinstance(value, str) or not value.strip()
        for key, value in conditions.items()
    ):
        raise ValueError(f"{field} must map a key to one explicit value")
    return dict(conditions)


def _condition_conflicts(conditions, context):
    return {
        key: dict(requested=value, declared=conditions[key])
        for key, value in context["conditions"].items()
        if key in conditions and conditions[key] != value
    }


def _project_source(source):
    if (not isinstance(source, dict) or source.keys() - {"path", "href", "locator"}
            or len(source.keys() & {"path", "href"}) != 1):
        raise ValueError("Project source requires either a local path or public href, and a locator")
    location = "path" if "path" in source else "href"
    model_selection._text_fields(source, (location, "locator"))
    if "href" in source and not _public_url(source["href"]):
        raise ValueError("Project source href must be a public HTTP(S) link")
    return dict(source)


def _project_findings(request, context):
    project = {}
    for field in ("project_evidence", "project_gaps"):
        items = request.get(field, [])
        if not isinstance(items, list):
            raise ValueError(f"{field} must be a list")
        project[field] = [_project_finding(item, context, gap=field == "project_gaps") for item in items]
    return project


def _project_finding(item, context, *, gap):
    required = {"route", "step", "layer", "source", "claim"}
    optional = {"target", "scope", "conditions", "observable", "limitations",
                "observed_result", "reproducer", "consumes", "produces"}
    if gap:
        required.update({"category", "required_work", "acceptance_checks"})
    if not isinstance(item, dict) or required - item.keys() or item.keys() - required - optional:
        raise ValueError("Project declaration requires route, step, layer, source and claim; gaps also require category, required_work and acceptance_checks")
    text_fields = {"step", "layer", "claim"} | (item.keys() & {
        "target", "scope", "observable", "observed_result", "reproducer",
    })
    model_selection._text_fields(item, text_fields)
    if item.get("target", context["target"]).strip() != context["target"]:
        raise ValueError("Project declaration target must match the benchmark target")
    if item["layer"] not in LAYERS and item["layer"] != "project_tool":
        raise ValueError("Project declaration layer must name an evidence layer or project_tool")
    route = item["route"]
    model_selection._text_fields(route, ("solver", "model"))
    if route.keys() - {"solver", "model", "version"}:
        raise ValueError("Project route requires solver and model with an optional version")
    if route.get("version") is not None:
        model_selection._text_fields(route, ("version",))
    conditions = _declared_conditions(item.get("conditions", {}), "Project conditions")
    record = dict(
        item, route=dict(route, version=route.get("version")), target=context["target"],
        source=_project_source(item["source"]), conditions=conditions,
        condition_conflicts=_condition_conflicts(conditions, context), status="pending_verification",
    )
    for key in ("limitations", "consumes", "produces"):
        if key in item:
            record[key] = _text_list(item[key], f"Project {key}")
    if gap:
        model_selection._text_fields(item, ("category", "required_work"))
        if item["category"] not in PROJECT_GAP_CATEGORIES:
            raise ValueError("Project gap category must be implementation_gap, missing_input, environment or validation_reference")
        if not {"observed_result", "reproducer"} & item.keys():
            raise ValueError("Project gap requires an observed_result or reproducer note")
        record["acceptance_checks"] = _text_list(item["acceptance_checks"], "Project gap acceptance_checks")
        if not record["acceptance_checks"]:
            raise ValueError("Project gap requires at least one acceptance check")
    return record


def _external_candidate(route, context):
    required = {"solver", "model", "implementation", "reduction", "native_quantities",
                "required_inputs", "evidence"}
    if (not isinstance(route, dict) or required - route.keys()
            or route.keys() - required - {"version", "conditions", "mechanisms", "applicability"}):
        raise ValueError("External route requires solver, model, implementation, reduction, native_quantities, required_inputs and evidence")
    model_selection._text_fields(route, ("solver", "model", "implementation"))
    for field in ("version", "applicability"):
        if field in route and route[field] is not None:
            model_selection._text_fields(route, (field,))
    conditions = _declared_conditions(route.get("conditions", {}), "External route conditions")
    mechanisms = _text_list(route.get("mechanisms", []), "external route mechanisms")
    reduction = _text_list(route["reduction"], "external route reduction")
    quantities = _text_list(route["native_quantities"], "external route native_quantities")
    inputs = _text_list(route["required_inputs"], "external route required_inputs")
    if not quantities:
        raise ValueError("External route must identify at least one native quantity")
    sources = route["evidence"]
    if not isinstance(sources, list) or not sources:
        raise ValueError("External route evidence must include at least one located source")
    for source in sources:
        fields = {"scope", "locator", "claim"}
        model_selection._text_fields(source, fields)
        location = source.keys() - fields
        if location not in ({"href"}, {"path"}):
            raise ValueError("Route evidence requires one public href or a project path, scope, locator and claim")
        _project_source({k: source[k] for k in location | {"locator"}})
    evidence = _evidence(None)
    evidence["solver_documentation"] = dict(
        status="pending_verification", sources=[dict(s, status="pending_verification") for s in sources],
    )
    return dict(
        source_kind="submitted_route", solver=route["solver"], version=route.get("version"),
        model=route["model"], implementation=route["implementation"], status="pending_verification",
        applicability=route.get("applicability"), conditions=conditions, mechanisms=mechanisms,
        required_inputs=inputs, condition_conflicts=_condition_conflicts(conditions, context),
        environment_status="not_checked",
        reverse_path=dict(target=context["target"], reduction=reduction, native_quantity=quantities,
                          model=route["model"], required_inputs=inputs),
        evidence=evidence, requested_target_validated=False,
    )


def _source(item, pointer, capability_id=None):
    source = item.get("url") or item.get("source")
    published_path = PUBLIC_PATHS.get(source) or RELOCATED_EVIDENCE.get((capability_id, source))
    link = source if _public_url(source) else REPO + published_path if published_path else None
    result = {**item, "href": link, "catalogue_href": pointer}
    if (capability_id, source) == ("openfoam_opencfd.steady_incompressible", "START_HERE.md"):
        result["linked_scope"] = "Public reduced-mesh turbulent pipe run only."
    return result


def _capability_pointer(solver):
    return REPO + f"navifield/capability_data/{solver}.json"


def _evidence(pointer, *, sources=(), capabilities=(), adapter=None, benchmarks=()):
    levels = {
        layer: {"status": "not_available", "sources": []} for layer in LAYERS
    }
    for layer, category in LAYERS.items():
        for capability in capabilities:
            cap_pointer = _capability_pointer(capability["solver"])
            levels[layer]["sources"].extend(
                dict(_source(item, cap_pointer, capability["id"]), capability_id=capability["id"])
                for item in capability["evidence"][category]
            )
    levels["solver_documentation"]["sources"].extend(
        _source(item, pointer) for item in sources if item.get("kind") != "physics_reference"
    )
    levels["target_reference"]["sources"].extend(
        _source(item, pointer) for item in sources if item.get("kind") == "physics_reference"
    )
    if adapter:
        levels["navifield_integration"]["sources"].append(dict(
            adapter=adapter["id"], prepare_command=adapter["prepare_command"],
            href=REPO + "navifield/strip_control.py", catalogue_href=pointer,
            scope="Public adapter recorded for this chain and its stated scope.",
        ))
    for record in benchmarks:
        summary = {
            k: record[k] for k in ("id", "title", "kind", "native_status", "scope", "limitations",
                                   "reference_measurement", "source_commit", "station_receipt_sha256",
                                   "experiment_validation", "commercial_equivalence_tolerance", "evidence")
            if k in record
        }
        refs = dict(summary, locator=record["source_locator"], catalogue_href=pointer)
        levels["workstation_run"]["sources"].append(dict(refs, href=pointer))
        levels["target_reference"]["sources"].append(dict(refs, href=record["source_url"]))
    for layer, result in levels.items():
        if result["sources"]:
            result["status"] = (
                "catalogue_record_only" if not any(s["href"] for s in result["sources"])
                else "reference_candidate_only" if layer == "target_reference"
                else "recorded_for_stated_scope"
            )
    return levels


def _candidate(context, target, *, kind, solver, version, model, implementation, scope,
               conditions, mechanisms, inputs, reduction, quantities, evidence, **details):
    stated = context["conditions"]
    if any(key in stated and stated[key] not in values for key, values in conditions.items()):
        return None
    missing_inputs = details.pop("missing_inputs", sorted(set(inputs) - set(context["inputs"])))
    missing_conditions = details.pop("missing_conditions", sorted(conditions.keys() - stated.keys()))
    unreviewed = sorted(stated.keys() - conditions.keys())
    missing_mechanisms = sorted(set(context["mechanisms"]) - set(mechanisms))
    status = "partial_scope" if unreviewed or missing_mechanisms else (
        "needs_input" if missing_inputs or missing_conditions else "declared_scope_matches"
    )
    return dict(
        source_kind=kind, solver=solver, version=version, model=model, implementation=implementation,
        status=status, applicability=scope, conditions=conditions,
        required_inputs=list(inputs), missing_inputs=missing_inputs,
        missing_conditions=missing_conditions, unreviewed_conditions=unreviewed,
        missing_mechanisms=missing_mechanisms, environment_status="not_checked",
        reverse_path=dict(target=target, reduction=reduction, native_quantity=quantities,
                          model=model, required_inputs=list(inputs)),
        evidence=evidence, **details,
    )


def _capabilities(db, identifiers):
    return [json.loads(row[0]) for ident in identifiers for row in db.execute(
        "SELECT body FROM capabilities WHERE id=?", (ident,)
    )]


def _target_rows(db, target, context, cards):
    pointer = CATALOGUE + "/targets"
    for card in cards:
        capabilities = _capabilities(db, card.get("related_capabilities", []))
        inputs = set(card["inputs"]) | set(target_selection.DEFINITIONS.get(target, {}))
        for when, extra in card.get("extra_inputs", {}).items():
            key, _, value = when.partition("=")
            if context["conditions"].get(key) == value:
                inputs.update(extra)
        row = _candidate(
            context, target, kind="target", solver=card["solver"], version=card["version"],
            model=card["model"], implementation=card["role"], scope=card["applicability"],
            conditions=card["conditions"], mechanisms=card["mechanisms"], inputs=sorted(inputs),
            reduction=card["exchanges"], quantities=_native_outputs(capabilities),
            evidence=_evidence(pointer, sources=card["evidence"], capabilities=capabilities),
            catalogue_href=pointer, exclusions=card["exclusions"], checks=card["checks"],
            custom_work=card["custom_work"], related_capabilities=card.get("related_capabilities", []),
        )
        if row:
            yield row


def _target_cards(db, target, context):
    for entry in target_selection.inventory(db, context["solver"], context["version"], target):
        yield entry
        yield from entry.get("variants", [])


def _native_outputs(capabilities):
    return [dict(output, capability_id=cap["id"], origin="catalogued_output", native_status="unspecified")
            for cap in capabilities for output in cap["outputs"]]


def _model_rows(db, target, context):
    pointer = CATALOGUE + "/models"
    for summary in model_selection.profiles(db, solver=context["solver"], version=context["version"]):
        if target not in summary["goals"]:
            continue
        model = model_selection.profiles(db, summary["domain"], summary["solver"],
                                         summary["version"], summary["model"])[0]
        assessment = model_selection._assessment(model, dict(
            goals=[target], mechanisms=context["mechanisms"], known_inputs=context["inputs"],
            conditions=context["conditions"],
        ))
        if assessment is None:
            continue
        capabilities = _capabilities(db, model.get("capability_ids", []))
        inputs = [item["key"] for item in model["inputs"] if all(
            context["conditions"].get(key) in values for key, values in item.get("when", {}).items()
        )]
        row = _candidate(
            context, target, kind="model", solver=model["solver"], version=model["version"],
            model=model["model"], implementation=model.get("implementation", "unspecified"),
            scope=model["basis"], conditions=model["conditions"], mechanisms=model["mechanisms"],
            inputs=inputs, reduction=model["couplings"],
            quantities=model["outputs"],
            evidence=_evidence(pointer, sources=model["evidence"], capabilities=capabilities),
            missing_inputs=assessment["missing_inputs"], missing_conditions=assessment["missing_conditions"],
            input_details=model["inputs"], input_alternatives=assessment["input_alternatives"],
            derivable_inputs=assessment["derivable_inputs"], catalogue_href=pointer, assumptions=model["assumptions"],
            checks=model["limitations"], custom_work=model.get("custom_work"),
            related_capabilities=model.get("capability_ids", []),
        )
        if row:
            yield row


def _chain_rows(db, target, context):
    pointer = CATALOGUE + "/chains"
    specs = db.execute("SELECT chain,body FROM chain_specs ORDER BY chain")
    for identifier, body in specs:
        spec = json.loads(body)
        intake = spec.get("intake", {})
        goal = intake.get("goal_aliases", {}).get(target, target)
        if goal not in spec["goals"]:
            continue
        for chain in device_chains.inventory(db, context["solver"], context["version"], identifier):
            steps = chain["steps"]
            terminals = {s["id"] for s in steps if goal in s.get("ports", {}).get("outputs", [])}
            if goal in intake.get("goal_terminal_steps", {}):
                terminals = {intake["goal_terminal_steps"][goal]}
            used = set(terminals)
            for step in reversed(steps):
                if step["id"] in used:
                    used.update(step["depends_on"])
            selected = [s for s in steps if s["id"] in used] if used else steps
            relevant = {ref for step in selected for ref in step["evidence"]}
            inputs = {item["key"]: item["meaning"] for item in (
                chain["required_inputs"] + chain["goal_inputs"].get(goal, [])
            )}
            for rule in chain["conditional_inputs"]:
                if context["conditions"].get(rule["condition"]) in rule["values"]:
                    inputs.update((item["key"], item["meaning"]) for item in rule["inputs"])
            row = _candidate(
                context, goal, kind="chain", solver=chain["solver"], version=chain["version"],
                model=identifier, implementation=chain["implementation"], scope=chain["scope"],
                conditions=chain["conditions"], mechanisms=chain["mechanisms"], inputs=inputs,
                reduction=[s for s in selected if s["id"] in terminals],
                quantities=[dict(step=s["id"], quantities=s["produces"], origin="chain_output")
                            for s in selected if s["id"] not in terminals],
                evidence=_evidence(pointer, sources=[s for s in chain["sources"] if s["id"] in relevant],
                                   adapter=chain.get("native_adapter"), benchmarks=chain.get("benchmarks", [])),
                catalogue_href=pointer, chain_steps=selected, input_details=inputs, checks=chain["checks"],
                custom_work=chain["custom_work"], related_capabilities=intake.get("capability_ids", []),
            )
            if row:
                yield row


def _capability_rows(capabilities, target, context):
    for capability in capabilities:
        solver = capability["solver"]
        pointer = _capability_pointer(solver)
        # This index describes conditions as a list of predicates rather than a key/value map.
        supplied = set(context["conditions"].values())
        conditions = {key: [value] for key, value in context["conditions"].items()
                      if value in capability["conditions"]}
        yield _candidate(
            context, target, kind="capability", solver=solver, version=capability["version"],
            model=capability["module"], implementation="catalogued_module", scope=capability["scope"],
            conditions=conditions, mechanisms=[], inputs=[i["id"] for i in capability["inputs"]],
            reduction=[], quantities=_native_outputs([capability]),
            evidence=_evidence(pointer, capabilities=[capability]),
            missing_conditions=sorted(set(capability["conditions"]) - supplied),
            catalogue_href=pointer, capability_id=capability["id"],
            input_details=capability["inputs"], checks=[capability["validation"]],
            condition_predicates=capability["conditions"],
        )


def _references(db, targets):
    papers = {item["id"]: item for target in targets for item in paper_cases.query(db, target=target)}
    references = []
    for ident in papers:
        paper = paper_cases.query(db, identifier=ident)
        reproduction = paper.get("reproduction", {})
        references.append(dict(
            **papers[ident], href=paper["source_url"], locator=paper["source_locator"],
            status="reference_candidate_only", conditions=paper["conditions"],
            observations=[obs for obs in paper["observations"] if obs["quantity"] in targets],
            reproduction={k: reproduction[k] for k in ("status", "scope", "routes") if k in reproduction},
        ))
    return references


def _readouts(db, target, context):
    attached = db.execute("""
        SELECT DISTINCT target FROM target_readouts AS r
        WHERE r.target=? OR EXISTS (SELECT 1 FROM json_each(r.body, '$.outputs') WHERE value=?)
        ORDER BY target
    """, (target, target)).fetchall()
    for (registered_target,) in attached:
        selected = target_selection.select(db, dict(
            domain="engineering_targets", goals=[registered_target], mechanisms=context["mechanisms"],
            conditions=context["conditions"], known_inputs=context["inputs"],
        ), solver=context["solver"], version=context["version"])
        for item in selected["measurement_options"]:
            method = item["method"]
            if target != registered_target and target not in method.get("outputs", []):
                continue
            yield dict(item, target=target, catalogue_href=CATALOGUE + "/readouts",
                       requested_target_validated=False)


def _gaps(candidates):
    for row in candidates:
        if (row["implementation"] != "custom" or row["unreviewed_conditions"]
                or row["missing_mechanisms"] or row["missing_conditions"]):
            continue
        steps = [step for step in row.get("chain_steps", []) if step["implementation"] == "custom"]
        if steps:
            for step in steps:
                yield dict(target=row["reverse_path"]["target"], solver=row["solver"], version=row["version"],
                           model=row["model"], step=step["id"], scope=row["applicability"],
                           required_work=step["operation"], checks=row["checks"], catalogue_href=row["catalogue_href"],
                           status="catalogued_custom_step")
        elif row.get("custom_work") and row["source_kind"] != "chain":
            yield dict(target=row["reverse_path"]["target"], solver=row["solver"], version=row["version"],
                       model=row["model"], step="model_or_readout", scope=row["applicability"],
                       required_work=row["custom_work"], checks=row["checks"], catalogue_href=row["catalogue_href"],
                       status="catalogued_custom_step")


def _lookup(db, term, context):
    term = term.casefold()
    targets = sorted({row[0] for row in db.execute(
        "SELECT DISTINCT quantity FROM quantities WHERE direction='outputs' AND alias=?", (term,)
    )}) or [term]
    candidates, scope_notes, readouts = [], [], []
    for target in targets:
        cards = list(_target_cards(db, target, context))
        rows = [*_target_rows(db, target, context, cards), *_chain_rows(db, target, context),
                *_model_rows(db, target, context)]
        caps = capability_kb.query(target, solver=context["solver"], version=context["version"])
        used = {ident for card in cards if card["role"] == "configured"
                for ident in card.get("related_capabilities", [])}
        rows.extend(_capability_rows([c for c in caps if c["id"] not in used], target, context))
        for row in rows:
            if row["implementation"] in {"supporting_role", "insufficient_evidence", "mesh_only", "coupling_only"}:
                scope_notes.append(row)
            else:
                candidates.append(row)
        if model_selection.IDENTIFIER.fullmatch(target):
            readouts.extend(_readouts(db, target, context))
    return targets, candidates, scope_notes, readouts


def _related_lookups(db, terms, context):
    for term in dict.fromkeys(terms):
        targets, candidates, scope_notes, readouts = _lookup(db, term, context)
        yield dict(
            quantity=term, catalogue_targets=targets, candidates=candidates,
            catalogue_scope_notes=scope_notes, readout_options=readouts,
            status="catalogue_matches" if candidates or readouts else "catalogue_unresolved",
            relationship_to_requested_target="unverified",
        )


def benchmark(request: dict) -> dict:
    """Compare catalogue-backed routes and submitted leads for one declared target."""
    from . import selection_leads
    from .selection_answer import selection_answer

    context, external, routes, related_terms, project = _request(request)
    has_project_findings = any(project.values())
    with closing(capability_kb.connect()) as db:
        targets, candidates, scope_notes, readouts = _lookup(db, context["target"], context)
        references = _references(db, targets)
        related = list(_related_lookups(db, related_terms, context))
        leads = selection_leads.lookup(db, targets=targets, solver=context["solver"],
                                       version=context["version"], conditions=context["conditions"])
    next_steps = []
    if candidates or readouts:
        next_steps.append("Check relevant conditions, declared input values, and local case and solver availability.")
    else:
        next_steps.append("Check target terminology, operating conditions, and versioned public sources for a route.")
    if len(targets) > 1:
        next_steps.append("Identify which of the indexed target definitions matches the requested observable.")
    if external or routes:
        next_steps.append("Verify submitted sources, version and scope before relying on them.")
    if has_project_findings:
        next_steps.append("Review project evidence and claims against the bound route, observable and conditions.")
    if related:
        next_steps.append("Verify the transformation from each relevant related quantity to the requested target.")
    next_steps.append("Compare like-defined quantities and operating conditions before claiming target validation.")
    result = dict(
        schema_version=1, target=context["target"], query=context, catalogue_targets=targets,
        status=("catalogue_matches" if candidates or readouts else
                "pending_verification" if external or routes or has_project_findings else "catalogue_unresolved"),
        candidates=candidates, catalogue_scope_notes=scope_notes, readout_options=readouts,
        reference_candidates=references, implementation_gaps=list(_gaps(candidates)) if len(targets) == 1 else [],
        external_evidence=external, external_candidates=routes, related_quantity_results=related,
        requested_target_validated=False, next_steps=next_steps, selection_leads=leads, **project,
    )
    result["selection_answer"] = selection_answer(result)
    return result
