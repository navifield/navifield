# Project-local extensions

Use `navifield assess requirements`, `assess benchmark` and `assess interface` to record the target and the actual obstacle. Check Open's existing operations and the relevant upstream documentation or source. A missing catalogue hit is a reason to investigate. If the required data or reference is absent, record what needs to be supplied. When the inputs are adequate and the operation itself is missing, implement a small extension in the client project.

## The bundle and the port contract

A bundle is a directory containing the following files.

| File | Contents |
| --- | --- |
| `extension.json` | UTF-8 object with `schema_version` (1), stable `id`, `version`, `title`, `entrypoint`, `targets` (list of target names and aliases), `applicability` (scope and prerequisites), `dependencies` (list of dependency descriptions, which the user provides), `verification` (independent check to use), and `inputs` and `outputs` port maps. |
| The single root `.py` named by `entrypoint` | Project-owned Python entrypoint, invoked using the Python environment that runs Open. It receives two positional arguments, the staged request JSON and the path at which to write result JSON. |
| `validation.json` | Included in an exported verified bundle. Binds one independent comparison to the version and exact code and interface identity. |

Each port map uses short stable keys, such as `measurements`. Its values are [quantity interface descriptors](quantity-interface.md) with `quantity_id`, `definition`, `dimension`, `unit`, `rank` and `basis`. The manifest may also bind `frame`, `orientation`, `reference`, `region`, `time`, `operating_state` and `temperature_kind` where part of the reusable contract. Values for unbound fields are supplied by the project request. The client is responsible for checking the operation's physical assumptions and applicability. Start a new version to change the implementation or manifest.

The invocation request contains three objects.

- `inputs` maps port keys to `{"file":"data/measurements.csv","quantity":{...}}`. Paths refer to existing files within the project. The full `quantity` descriptor includes the actual region, time, state, reference and source.
- `outputs` maps output port keys to the full desired quantity descriptors. This scopes the expected result to the present project.
- `config` contains the operation-specific settings described by the extension author.

The Python entrypoint receives staged inputs, so load each input by its `file` path in the supplied request. Use `config` for parameters that vary between studies. Write a UTF-8 JSON object of the form `{"outputs":{"result":{"value":1.25,"quantity":{...}}}}`. Use the actual output port keys, finite real values and full quantity descriptors. Open checks all input and output interfaces. An incompatible, unresolved or conversion-required transfer has to be addressed explicitly before a direct connection is ready. The entrypoint should also reject malformed input and out-of-scope data.

## Install, verify and run

Use `inspect` to read the descriptor and compute its identity. For a self-authored bundle, inspect it and use the reported `bundle_sha256`. For a transfer, get that value from the sender and compare it to the local inspection. Check the code and the request before execution. The bundle SHA includes any attached verification receipt. The extension SHA covers only the interface manifest and actual entrypoint. Discovery matches the extension ID, each declared target alias, or its output quantity ID or definition, ignoring letter case. Include the names clients will actually query in `targets`.

```text
navifield extensions inspect my-bundle
navifield extensions import --project . --expect-sha256 <bundle-sha256> my-bundle
navifield extensions show --project . <extension-id> <version>
navifield assess benchmark target.json --project .
```

Before the first project use, prepare a small fixture and a separately reproducible reference. A reference JSON has the following structure.

```json
{
  "source": "references/calibration.md#test-1",
  "method": "Independent analytical or measurement procedure, with the scope recorded here.",
  "values": {"result": {"value": 1.25, "abs_tol": 0.001}}
}
```

Values use the expected output port units. Compare each port with an absolute tolerance established independently of the extension output. Exercise a wrong port or missing prerequisite as a separate check. Failed comparisons do not produce a passing verification record.

```text
navifield extensions verify --project . <extension-id> <version> --request fixture.json --reference reference.json --allow-execution
navifield extensions run --project . <extension-id> <version> --request study.json --allow-execution
navifield extensions result --project . --rid <run-id>
navifield show --project . --rid <run-id> --full
navifield extensions export --project . <extension-id> <version> handoff-bundle
```

The explicit execution flag applies to the reviewed program and this invocation. The entrypoint runs as a local Python program with the permissions of the calling environment. Verification and runs use Open's ordinary local run records, including a run ID. A successful verification records the reference, tolerances, observed values, and hashes of the extension and inputs. A passing fixture makes that exact extension eligible to run. For the original study and each reused study, keep the invocation, result and separate comparison for the actual target. The result reader identifies the original run and extension identity.

In another project, repeat the capability query before and after explicit `import`. Read the imported validation scope and match the transfer for the new data. Only the study request and inputs need to change when the contract fits. A new code or manifest identity needs its own verification. A record imported from the sender remains scoped to the sender's recorded test rather than certifying the new study.
