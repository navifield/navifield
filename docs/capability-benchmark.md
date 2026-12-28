# Compare open-source routes for one target

Run `navifield assess benchmark benchmark.json` in the project environment, or pass the same object to `navifield.capability_benchmark.benchmark`. The output is JSON. The command reads the installed catalogue and records any supplied source leads. It requires no solver or model service.

```json
{
  "target": "pressure_drop",
  "mechanisms": ["flow"],
  "conditions": {
    "flow_domain": "free_fluid",
    "flow_phase": "single_phase",
    "compressibility": "incompressible",
    "operation": "steady",
    "pressure_definition": "static_difference"
  },
  "solver": "openfoam_opencfd",
  "version": "v2606",
  "inputs": ["geometry", "flow_rate"]
}
```

Only `target` is required. Use a catalogue target ID or an exact indexed quantity alias such as `压降`. The JSON preserves the supplied name and lists the terms searched in `catalogue_targets`. Supply `mechanisms` and `inputs` as arrays of catalogue IDs. `inputs` declares availability by ID and does not submit values. Use one explicit value per condition key. Supply `solver` and `version` as exact catalogue identifiers when relevant. Omit absent conditions and inputs. Use `navifield capabilities target-inventory` and `navifield capabilities chain-inventory` to inspect the catalogue vocabulary and scopes.

Each `candidates` row gives a solver and version, model or chain, implementation mode and its applicable conditions. `reverse_path` traces the target through the documented readout or reduction, the quantities the catalogue associates with the steps, the model and its input IDs. The catalogue may only specify some of these links. A listed capability output can itself require a reduction. `chain_steps`, where present, shows the computations and handoffs in dependency order. Use it with `checks` and the cited source to confirm actual native fields, units, locations and sampling requirements.

`missing_inputs` and `missing_conditions` identify information to verify. `partial_scope` indicates unreviewed conditions or mechanisms. `declared_scope_matches` means that the stated IDs cover the indexed conditions and required inputs. Check actual input values and whether a compatible solver, deck, mapping and result reader are available. The lookup returns `environment_status: not_checked`. `catalogue_scope_notes` records software with a supporting role or insufficient evidence for the target. `readout_options` contains independent measurement or reduction methods, when indexed.

## Evidence and limits

Each candidate includes four evidence layers.

| Layer | Evidence to review |
| --- | --- |
| `solver_documentation` | Versioned upstream sources, manuals or examples for the stated capability or operation. |
| `navifield_integration` | A recorded integration or adapter and the scope it covers. A configuration recipe can exist with no recorded Open integration. |
| `workstation_run` | A historical run record within its stated scope. Retain the original `native_status` where provided, including failed criteria. |
| `target_reference` | Reference candidates such as a benchmark, paper or historical comparison. Compare definitions, regions, signs, operating conditions, and time or averaging before using a reference for validation. |

`not_available` indicates that the indexed route supplies no record for that layer. `catalogue_record_only` indicates that the catalogue quotes a record whose direct source link is unavailable. `recorded_for_stated_scope` points to supporting material within the row’s evidence scope. `reference_candidate_only` asks the agent to evaluate comparability. `requested_target_validated` stays false because lookup does not inspect project data. `reference_candidates` can supply published targets even when a route cannot be located. Use source URLs, locators and catalogue identifiers to check their definitions and reproduction status.

`implementation_gaps` identifies custom work explicitly recorded for a scoped route when the supplied conditions and mechanisms cover that scope. Review its target, step, work and checks. Some routes also need project data. Compare any other candidate routes before concluding the project needs development.

## Add an upstream source when the lookup is empty

An empty catalogue result is `catalogue_unresolved`. Search official upstream manuals, versioned source or primary literature. Return a source with its claim and scope as a lead for review.

```json
{
  "target": "study_specific_observable",
  "external_evidence": [
    {
      "href": "https://example.org/versioned-solver-manual",
      "scope": "The documented output and conditions to check against the requested quantity.",
      "locator": "Example placeholder for a section, equation or source path"
    }
  ]
}
```

Replace the example URL and scope with the actual public source. Evidence entries require `href` and `scope`, with optional `solver`, `version` and `locator`. The tool records them as `pending_verification`. It does not fetch the links. The top-level `catalogue_matches` means an indexed route or readout was found. If neither was found, the status is `pending_verification` with submitted leads or `catalogue_unresolved` without them.

### Record a proposed route from upstream evidence

Use `external_routes` when the host has enough information to outline a route for the requested observable. Use `related_quantities` if intermediate fields are worth checking separately against the local catalogue. The following entries illustrate the format.

```json
{
  "target": "signed energy across a selected boundary and time window",
  "related_quantities": ["wall_heat_flux"],
  "external_routes": [
    {
      "solver": "Example solver",
      "version": null,
      "model": "Example heat-transport module",
      "implementation": "configured",
      "applicability": "Transient heat transport across the selected surface",
      "conditions": {"operation": "transient"},
      "reduction": ["Integrate outward normal heat flux over the surface and common time window."],
      "native_quantities": ["Signed normal heat flux density [W/m²]"],
      "required_inputs": ["Surface selection, normals and areas", "Sampling times and integration interval"],
      "evidence": [
        {
          "href": "https://example.org/versioned-solver-manual",
          "locator": "Section 5.1, boundary outputs",
          "scope": "Native output of pointwise flux on a selected face",
          "claim": "The manual describes signed normal flux output in W/m²."
        }
      ]
    }
  ]
}
```

Each route belongs to the requested `target`. Specify the software, model or module, proposed implementation, ordered `reduction`, at least one `native_quantities` entry, `required_inputs`, and at least one source with `href`, `locator`, `scope` and `claim`. Provide these steps, quantities and inputs as text arrays. Include units and definitions where available. `version` may be omitted or `null` when unknown. `conditions`, `mechanisms` and `applicability` are optional. The tool records disagreements on shared condition keys under `condition_conflicts`. During review, check the cited version and whether the source supports the reduction as well as the native fields.

Submitted routes appear in `external_candidates` with `pending_verification`. The documented upstream claim and the proposed transformations remain declarations until checked. `related_quantity_results` reports a separate catalogue lookup for each quantity with its relation to the primary target marked `unverified`. A match for a related field, a proposed external route, and any custom work stated only by the submitter are insufficient on their own to resolve a delivery route or establish an implementation gap.

### Record evidence and blockers from the project

A project-owned script can be a proposed external route. In its evidence entry supply a local
`path` in place of `href`, plus the same `scope`, `locator` (function or lines) and `claim`.
`assess alternative` checks that the file exists relative to the requirements. The route remains a
client declaration pending verification. Use `layer: "project_tool"` for a project-owned reader,
converter or its evidenced implementation gap. Reserve `navifield_integration` for a product integration.

Use `project_evidence` to record what a project artifact reports, and `project_gaps` for a scoped blocker claim. Bind each record to a `route` with `solver`, `model` and optional `version`, a named `step`, and one of the four evidence `layer` keys above. Supply a `claim` and a `source` with either a local `path` or public `href`, plus a `locator` such as a line range, figure or JSON pointer. The target is inherited from the request. An explicit `target` must match it.

```json
{
  "target": "time-averaged normal heat flux through the selected surface",
  "project_evidence": [
    {
      "route": {"solver": "Example solver", "model": "Example heat model", "version": "1.2"},
      "step": "Read surface flux history",
      "layer": "workstation_run",
      "source": {"path": "results/example-log.json", "locator": "/surface_readout"},
      "claim": "The run log records the surface flux samples and timestamps.",
      "observable": "Outward normal heat flux density in W/m² over the selected surface",
      "conditions": {"operation": "transient"},
      "limitations": ["The summary contains no independently aligned comparison."]
    }
  ]
}
```

`scope`, `observable`, `observed_result` and `reproducer` accept text. `conditions` maps keys to explicit string values. `limitations`, `consumes` and `produces` accept text arrays. Record measurement definitions, inputs, outputs and version details that determine whether the claim applies.

For `project_gaps`, use the same base record and supply `category` (`implementation_gap`, `missing_input`, `environment` or `validation_reference`), an `observed_result` or `reproducer`, `required_work` and at least one item in `acceptance_checks`. Use `implementation_gap` for a claim about a specific absent model, operation, transfer or reader. Use the other categories for missing information, environment prerequisites or an unavailable comparison.

The tool echoes both lists with `pending_verification` and flags disagreements on shared conditions. It reads no files or links in the declarations. Review version, artifact, conditions and observable definition before relying on the claim. Prior catalogue evidence, assessed implementation gaps and target validation status retain their existing meanings.
