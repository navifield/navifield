# Trace a research result and reopen it by run ID

A project and run ID let your coding agent find the original output, explain how it read the target quantity, and show the comparison that supports the result. Use `navifield show` and `navifield report` for the execution and solver reports. Use `navifield evidence` to connect the run to the research question and its checks.

## Start with the question and source

Record the target, its physical definition, unit, region, and operating conditions. Include an exact write time or candidate when it affects which data to read. For a software-selection request, check the catalogue and upstream sources. Ask for the essential missing information when the target or intent is unclear. Before starting a trial, describe the proposed inputs, assumptions, executable steps and desired output, then obtain the user's confirmation. One confirmation covers that plan. Reconfirm a material change to the physics or budget.

If the calculation ran through `navifield run` or `navifield extensions run`, keep the actual run ID. If the original output already exists, put it in the project and register the files with `evidence capture`. This records a local capture, without launching a solver. Record the producer and provenance from the supplied material. The capture ID identifies this local operation. Include the upstream run or source identifier in `origin` where available.

From the project directory, hash the source bytes. This PowerShell example prints the lowercase SHA-256 for one file.

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath 'received/native-output.txt').Hash.ToLowerInvariant()
```

Save a manifest such as `capture.json`, using actual producer information, input versions, and file hashes. The files and values below illustrate the structure. Include any mesh, probe table, or original log required to reproduce the readback. Use project-relative paths.

```json
{
  "producer": {
    "program": "solver name from supplied records",
    "version": "solver version from supplied records",
    "origin": "source reference and original run identifier"
  },
  "conditions": {"scenario": "documented load case A"},
  "input_versions": {"case": "source input revision"},
  "files": [
    {
      "path": "received/native-output.txt",
      "sha256": "replace with the 64-character SHA-256",
      "role": "native_output",
      "write_time": "4"
    }
  ]
}
```

```text
navifield evidence capture --project . --manifest capture.json
navifield evidence show --project . --rid r001
```

Use the ID returned by capture in place of `r001`. For an existing NaviField run, start with `evidence show` for its ID. Use the run's listed paths and hashes in the result request. These identify the recorded bytes even if another case is active. Match the source's candidate or write time to the target when the source inventory supplies it. Keep the exact source field's physical region, unit and frame in view during the readback.

## Record the target, its readback and comparison

Read the target with the appropriate documented method or a project extension. Keep enough detail in `readback` for another reader to repeat the extraction. Set `authorization.mode` to `existing_data` for readback from existing material, or to `confirmed` for a trial with documented approval. The authorization reference points to the actual record. A separate comparison should identify its reference and method, use the same physical definition, unit, and conditions, and specify the absolute tolerance used to evaluate agreement.

Save a request such as `request.json`. Substitute the actual source path and SHA-256 from `evidence show` below. The readback and reference numbers here illustrate the request fields.

```json
{
  "plan": {
    "id": "readback-a",
    "summary": "Read the selected axial support reaction from the supplied output",
    "authorization": {
      "mode": "existing_data",
      "reference": "supplied results and original run record"
    },
    "conditions": {"scenario": "documented load case A"},
    "input_versions": {"case": "source input revision"}
  },
  "target": {
    "id": "axial-reaction",
    "quantity_id": "axial_support_reaction",
    "definition": "Axial reaction of support A, positive in the documented global +x direction",
    "unit": "N",
    "region": "support A",
    "write_time": "4"
  },
  "sources": [
    {
      "path": "replace with the source path from evidence show",
      "sha256": "replace with the source SHA-256"
    }
  ],
  "readback": {
    "method": "Read the axial component at support A in the native reaction table",
    "location": "load step 4, support A row, global x component",
    "value": 12.4
  },
  "reference": {
    "source": "independent fixture measurement record, load case A",
    "method": "Compare the calibrated axial reaction at the same support and load step",
    "value": 12.5,
    "unit": "N",
    "abs_tolerance": 0.2
  }
}
```

```text
navifield evidence record --project . --rid r001 --request request.json
navifield evidence show --project . --rid r001
navifield evidence report --project . --rid r001
```

The comparison applies to the recorded target and reference. File hashes check that the source bytes match the inventory. The project gives the physical assumptions, the choice of reference, and how to interpret the result. Keep those supporting records available for review.

### Link the plan's conditions and input versions

Add an optional top-level `bindings` object to the record request to identify what supports each claim in the plan. Use the same keys as `plan.conditions` and `plan.input_versions`. Paths and metadata must belong to the requested run. The following selectors illustrate the available forms.

```json
{
  "bindings": {
    "conditions": {
      "load_N": {"path": "model/r001/inputs/setup.json", "pointer": "/loads/0/newtons"},
      "write": {"artifact": "result/r001/captured/001-native-output.txt", "pointer": "/write_time"}
    },
    "input_versions": {
      "setup_sha256": {"path": "model/r001/inputs/setup.json"},
      "source_revision": {"metadata": "/supplied_native/input_versions/source_revision"}
    }
  }
}
```

A `path` plus a JSON Pointer reads a value from a retained JSON file. A `path` alone checks the retained file's SHA-256. For input versions, use a retained input. A capture can declare inputs with the roles `input`, `model`, `native_configuration` or `native_input`. An `artifact` selector addresses a property of the source inventory row, such as `write_time`. A `metadata` selector addresses the `run`, `supplied_native`, `extension` or `valve` fields returned by `evidence show`. JSON Pointer segments use `~1` for a slash and `~0` for a tilde.

An artifact's own SHA-256 proves an input version only when the artifact has a retained input identity. This rule applies to a path, the inventory row's `/sha256` property, and equivalent run metadata. An output log remains an output even if its bytes match an input. A retained JSON manifest can separately record an upstream input version. Point to that record, for example `/upstream/inputs/material/sha256`. When a historical output digest is reclassified, the current field is `unverified` and the original recorded state remains visible.

For older requests without selectors, Open checks unambiguous same-name conditions in retained metadata or top-level input JSON. It also checks input hash claims identified by their retained path or filename and extension input hashes by port. Missing or ambiguous sources appear as `unverified` in the binding table, separately from the numeric comparison. A contradiction returns `claim_conflict` with the field, declared value, retained value and its source. Reopening an older conflicting attempt shows the conflict and the original recorded status. Other objectives remain available and the old attempt file remains intact.

## Continue after a missing condition and reopen

When the readback cannot proceed, record the known source and target with the missing readback omitted, and describe the essential missing information in `next_action`. When a readback exists and the independent reference is missing, omit `reference`. The command records `missing_reference` and returns a nonzero exit code, so the readback value can be kept while its comparison stays pending.

After the condition or reference is supplied, keep the same plan, target, and exact source identities. Add `retry_of` with the previous attempt ID from `evidence show` and record the updated request against the original run ID. This creates a linked attempt and keeps the original failure visible. A change to the original source, physics, or target requires recording the changed conditions and evidence.

Open a new terminal or coding-agent session and use the persisted project location and actual run ID. The commands below read the stored inventory and target history and generate the report from those records.

```text
navifield evidence show --project path/to/project --rid r001
navifield evidence report --project path/to/project --rid r001
```

Keep the project together to retain its evidence. Before relying on a result, check its run, source identity, selected region and write time, and comparison status. If a source is missing or differs from its recorded hash, locate the intact archived source and resolve the discrepancy before citing the affected result.
