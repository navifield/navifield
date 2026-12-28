# Assess a new simulation question

A customer coding agent can use these tools together before proposing a simulation. They work offline and use the same installed catalogue as `route` and `capabilities`. The client reads the user's material, decides how to describe the physics and proposes any plan.

```text
navifield assess requirements request.json --output requirements.json
navifield assess benchmark benchmark.json --output benchmark-result.json
navifield assess interface interface.json --output interface-result.json
```

Each command takes a UTF-8 JSON request and prints one JSON response. The optional `--output` saves the result in a project file. A malformed request returns exit 2. By default a completed inspection returns exit 0; read its decision. For a selection handoff, `--require-answer` also lets a script detect missing answers.

## Produce a one-page alternative assessment

```text
navifield assess alternative --text "Can I reproduce Figure 4 with open software?" --markdown first.md --output first.json
navifield assess alternative requirements.json --search method=forceCoeffs --search case=cylinder --output lookup.json
navifield assess alternative requirements.json --proposals proposals.json --markdown assessment.md --output assessment.json
```

If the material already defines the targets, start directly with requirements.json. The customer agent reads the paper or vendor material and supplies the engineering interpretation. Add the original figure or file locator, original methods (`target_ids` assigns a method to particular targets), unknowns and targets as below. Keep distinct definitions or stations separate. When updating a previous generated record, use its source fields and omit computed `schema_version` and `review`. Deliver the new CLI result with its regenerated review. The lookup runs the installed route, DOI and per-target benchmark queries locally. Repeat `--search KIND=TERM` on the **final** command to preserve each broader search in the handoff. Supported kinds are quantity, process, method, model and case. Search results are leads. Inspect exact scope, version and conditions before proposing a route. Read-only assessment never contacts a model or starts a trial.

For an already-defined question the shortest handoff is two calls. First run `assess alternative requirements.json` with all needed searches to obtain per-target bindings. After inspecting the sources, submit the proposals on the second call and write both final outputs. Each target's `evidence_files` maps local paths to SHA-256 values (`null` denotes a missing file). The binding covers the target and its dependencies, applicable methods and unknowns, and referenced source records and local bytes. Use target evidence and method `target_ids` for independent sources. Unassigned sources and unscoped methods are common to the study. A local file introduced only in a benchmark proposal requires a reviewed pin alongside its binding, e.g. `"source_sha256": {"adapter.txt":"<64 lowercase hex digits>"}`. Compute it on the copy you inspect. A multi-target handoff's source must be common or cited by that target or its dependencies.

For a cold recheck, run the saved requirements and **original** proposal (including its pins) from the same project layout. Older reports remain readable as history. A changed method, target, source version, or local file requires inspection and a new binding or reviewed pin before resubmission. Keep prior versions in separately named files. Always check the process status and returned JSON. Selection and alternative validation failures return exit 2 and write the error to the requested working output paths when writable. If outputs cannot be written, discard them for this call. Every assessment is read-only. User confirmation and scientific validation are separate.

Use the proposal format below with each current binding from `selection.targets`. Supply upstream references and project observations using the benchmark schema. To describe the next executable step, add an optional `handoff` alongside `benchmark` in that target's proposal. Every handoff requires `kind`, `operation`, `inputs`, `output` and `acceptance` as text. Include `missing` for the key remaining limitation. Unanswered targets remain visible. The answered count describes the existing selection check separately from project data availability or validation.

| kind | Evidence and intended action |
| --- | --- |
| `clarify` | Ask the smallest question that changes the route or identify an upstream section to obtain. With no handoff, blocking questions in requirements take precedence. |
| `read_existing` | Name a `source_id` with a local result path and a precise locator (file paths are relative to requirements.json). Specify the field/column and its units in the operation. The tool checks file presence. Reading, mapping and verifying it is the next step. |
| `confirm_trial` | Supply `trial` intent, a located applicable case, `source_id`, a bound solver selection with a matching role and no open blocking questions. Give the case, operating inputs, outputs, reference and resource budget in the plan. The user must confirm that plan before execution. |
| `develop` | Name `gap_step` from a scoped `benchmark.project_gaps` implementation gap with a locator, reproducer or observation, and acceptance checks. Describe what the next agent needs to build inside the project. A catalogue miss does not qualify. |

For either a case or existing result, include `checks` with all five keys `definition`, `region`, `time`, `version`, `conditions`. Each is e.g. `{"status":"unknown","detail":"The file has no averaging window."}`; status may be `aligned`, `different` or `unknown`. Existing files can still be inspected for reference with open differences. Trial-case proposals require declared alignment. Review each declaration against its source. Direct comparison or conversion needs a separate physical interface check. Keep the request, local source files, final proposal and both outputs together. Wheel installations include this guide and AGENT.md under the environment's `share/navifield`.

## Check a selection handoff

1. Run `navifield assess selection requirements.json --output first.json`. Each target has its own ID, binding, selection stage, and remaining work. A local software lead gives a name, documented scope and limitations. A match on the quantity alone still requires checking the geometry and conditions. A paper reference or a link can help continue a search.
2. For each target that needs a fuller answer, prepare the usual [benchmark request](capability-benchmark.md) containing sources, the outputs the proposed software can supply, the steps to the requested result, and any evidenced gaps. Put it under that target's ID in a proposals file, as shown below. Use the binding from the current first result. A change to the bound target or study context requires reviewing the supplement again.
3. Run `navifield assess selection requirements.json --proposals proposals.json --require-answer --output selection.json`. Exit 1 lists unanswered targets in `missing_target_ids`. Exit 0 confirms the selection answers meet the structural checks. Review the physics, scope, local installation and any later solve separately.

The following Python snippet wraps an existing benchmark request for one proposed solver. Use the software, version and model of the specific route being recommended. Use `readout` for a method that only reads existing results. A fully documented exclusion can also answer a selection question within the scope of the investigated model.

```python
import json
from pathlib import Path

first = json.loads(Path("first.json").read_text(encoding="utf-8"))
request = json.loads(Path("benchmark.json").read_text(encoding="utf-8"))
target = first["targets"][0]
route = request["external_routes"][0]
roles = [{key: route[key] for key in ("solver", "model", "version") if key in route}]
roles[0]["role"] = "solver"
proposal = {target["id"]: {"binding": target["binding"], "requested_role": "solver",
                           "benchmark": request, "route_roles": roles}}
Path("proposals.json").write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
```

## Record the requirement

The original wording is the only required field for a first record. Supplement it as the user and source materials make each decision clear. Use one stable ID per target, source, original method and unknown. Here is a measured resonance comparison.

```json
{
  "original_request": "Can we compare our measured first mode with the supplier's result?",
  "intents": ["selection", "interpretation"],
  "scenario": {"description": "Vibration of a clamped specimen"},
  "sources": [{"id": "memo", "path": "supplier-note.pdf", "version": "Revision B"}],
  "targets": [{
    "id": "g1",
    "object": "specimen and fixture",
    "quantity": "first_natural_frequency",
    "definition": "First flexural resonance under the test fixture conditions",
    "unit": "Hz",
    "region": "specimen",
    "time": "linear modal state",
    "comparison": "compare to the measured first flexural resonance",
    "conditions": {"temperature": "room temperature"},
    "acceptance": "Align fixture constraints before comparing frequency error"
  }],
  "original_methods": [{
    "id": "m1",
    "category": "numerics",
    "description": "Linear eigenvalue analysis",
    "disclosure": "disclosed",
    "evidence": [{"source_id": "memo", "locator": "p. 2, Analysis settings"}]
  }, {
    "id": "m2",
    "category": "boundary",
    "description": "Fixture stiffness is unspecified",
    "disclosure": "undisclosed"
  }],
  "unknowns": [{
    "id": "u1",
    "field": "fixture stiffness",
    "question": "Can you share the fixture specification?",
    "impact": "The fixture influences the resonance comparison",
    "target_ids": ["g1"]
  }]
}
```

- `intents` accepts `selection`, `reproduction`, `trial` and `interpretation`. Several can coexist. Use an empty list when the user's purpose is unclear.
- A `scenario` is an object for context and known conditions. Targets support `depends_on` target IDs and `evidence` citations. Use `comparison`, `conditions` and `acceptance` as applicable. Leave unknown fields absent or null. Record questions that can affect the route as blocking unknowns.
- A source can have a `url`, `doi`, `path` or `reference`. Add a version or locator when known. `disclosed` and `inferred` method entries need a cited source with a locator such as a page, figure or release section. `inferred` also needs a `rationale`. Use `undisclosed` for missing details. The tool records citations supplied by the client.
- For a follow-up, pass a patch with matching IDs and use `navifield assess requirements update.json --existing requirements.json --output requirements.json`. The existing wording stays fixed. Add `notes` with the reply, fill the relevant fields, and set a resolved unknown's `status` to `resolved` with a `resolution`. Omitted fields and other sections stay in the record.

Read `review.missing_fields` and `review.blocking_unknowns` to see what could affect the answer. Choose the smallest necessary question. Evidence research can proceed while waiting for any missing detail. Execution permissions come from the user's explicit confirmation of a specific plan.

For a route-only question, a previously described measurement can be a supplied input even when the user has not shared its numeric value. Record its definition and when the value is needed. Before sending the answer, carry the saved independent comparison and its key conditions into the user-facing next action. This helps the next agent or reader reproduce the same observation.

## Check which tools can produce each target

Pass the target, known conditions and mechanisms to the [capability benchmark](capability-benchmark.md). Walk backwards from the desired result through the reduction, native quantity, model and required inputs. Review the four evidence layers separately. An upstream manual can establish what a version can output. A matching published test can establish a comparison for its own target, definition and conditions.

For a paper or original product document, record the original model and output operation with page, section, figure or source-path locators. Trace each candidate against those details. Report direct catalogue hits, related-quantity leads and independently checked upstream sources separately. An external route recorded in JSON stays pending. Identify the evidence for the exact integration and the result definition any native run or benchmark actually exercised.

For a defined target, name a usable open-source implementation even if the operation is a simple table calculation or reduction. Tie it to the exact function, command or worksheet expression, input columns and output, and cite versioned upstream material when available. Record standards and papers as method evidence. If those sources establish the method and an implementation remains unverified, keep the route open in the assessment.

With an empty catalogue, check available upstream references and record any useful links as external evidence pending verification. Use `external_routes` when the source supports a specific sequence of readouts, native fields and inputs. Use `related_quantities` to look up an intermediate field or a catalogue term explicitly. Attach project observations in `project_evidence` and specify scoped blockers in `project_gaps` with a source locator and a proposed acceptance check. These declarations have their own evidence scope. State consequential missing inputs, unavailable comparison conditions and confirmed implementation gaps separately. Pick an appropriate candidate in the client project after that review.

Add `--project <path>` to discover [project-local extensions](project-extensions.md) for the target. `candidates` and `external_candidates` keep their existing meanings. `project_extensions` lists separate local matches and their validation receipts. A prior extension verification is evidence for the recorded fixture. Check the current request and reference before claiming its result has been verified.

## Check each transfer before connecting tools

Describe the physical meaning, unit, representation, scope and reference of both ports using the [interface schema](quantity-interface.md). Add the source and a defined transformation when needed. For a derivation, bind the quantities, reference and companion inputs to the documented law. A declared law can include a symbolic expression and prerequisites for the interface to check. Keep the law's source and applicability in the client record for review. Read the reason codes as well as the status and path readiness. An unknown reference or averaging window can block a transfer even when the displayed units agree.

Record a transient port's time kind, actual clock, instant or window, and statistic. Use the missing-field result to identify what must be recovered. For temperature, state whether the port is an absolute value or a difference, and check the source's unit meaning before using an offset.

Keep the request record, benchmark results, interface checks and source notes together. For a selection question, those records support the answer. For a trial, present the model, key assumptions, required inputs, expected outputs, comparison and resource budget together. Wait for the user's explicit confirmation of that plan before running any calculation, including a demonstration script. [Agent guide](../AGENT.md)

In the final answer, carry forward the `comparison` and `acceptance` fields for the requested observable. An independent comparison uses an expected value with a separate basis, such as a published calibration point, a withheld measurement, a known solution, or a separate method. State the conditions that make it comparable. Reversing a transformation on the same record can catch copying errors. It cannot establish that the method, scale or physical mapping was correct. Keep any missing reference and the proposed check visible.
