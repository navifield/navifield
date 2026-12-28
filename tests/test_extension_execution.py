"""Exercise project extension validation and readback through the real local runner."""

from hashlib import sha256
import json

import pytest

from navifield import project, project_extensions
from navifield.extension_execution import invoke, read_result


_PORT = {
    "quantity_id": "sample_mass",
    "definition": "Mass of the designated sample.",
    "dimension": "mass",
    "unit": "kg",
    "rank": "scalar",
    "basis": "sample total",
}
_QUANTITY = {
    **_PORT,
    "frame": "not_applicable",
    "region": "sample A",
    "orientation": "not_applicable",
    "reference": "not_applicable",
    "time": "steady",
    "operating_state": {"sample": "A", "condition": "recorded at rest"},
    "source": "fixture note section 1",
}
_ENTRY = """\
import json
from pathlib import Path
import sys

request = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
config = request['config']
if config.get('exit'):
    sys.exit(config['exit'])
file = Path(request['inputs']['raw']['file'])
assert file.parent == Path('.')
value = int(file.read_text(encoding='utf-8'))
quantity = request['outputs']['mass']
if config.get('wrong_quantity'):
    quantity['region'] = 'sample B'
output = {'outputs': {'mass': {'value': value, 'quantity': quantity}}}
Path(sys.argv[2]).write_text(json.dumps(output), encoding='utf-8')
"""


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _install(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _write(bundle / "extension.json", {
        "schema_version": 1, "id": "mass-readout", "version": "1.0.0",
        "title": "Read sample mass", "entrypoint": "demo.py", "targets": ["sample mass"],
        "applicability": "Sample with a recorded total mass in kilograms.", "dependencies": [],
        "verification": "Compare with an independently recorded mass fixture.",
        "inputs": {"raw": _PORT}, "outputs": {"mass": _PORT},
    })
    (bundle / "demo.py").write_text(_ENTRY, encoding="utf-8")
    bundle_sha = project_extensions.inspect_bundle(bundle)["bundle_sha256"]
    project_extensions.import_bundle(root, bundle, bundle_sha)
    return root


def _request(root, **config):
    return {
        "inputs": {"raw": {"file": "observation.txt", "quantity": dict(_QUANTITY)}},
        "outputs": {"mass": dict(_QUANTITY)},
        "config": config,
    }


def _reference(root, value):
    return _write(root / "reference.json", {
        "source": "standalone fixture reference section 1", "method": "Read the separately recorded sample total.",
        "values": {"mass": {"value": value, "abs_tol": 0}},
    })


def test_extension_requires_direct_interface_and_pins_checked_local_results(tmp_path):
    root = _install(tmp_path)
    actual = 2**53 + 1
    observation = root / "observation.txt"
    observation.write_text(str(actual), encoding="utf-8")
    request = _request(root)
    path = _write(root / "case.json", request)
    run = lambda ref=None: invoke(root, "mass-readout", "1.0.0", path, ref)

    assert run() == {"status": "blocked", "reason": "validation_required"}
    request["inputs"]["raw"]["quantity"]["unit"] = "g"
    _write(path, request)
    blocked = run(_reference(root, actual))
    assert (blocked["status"], blocked["reason"], blocked["stage"]) == (
        "blocked", "interface_not_direct", "input")
    assert project.open_project(root)["runs"] == []

    _write(path, _request(root))
    mismatch = run(_reference(root, actual - 1))
    assert mismatch["status"] == "failed", mismatch
    assert mismatch["reason"] == "reference_mismatch", mismatch
    assert read_result(root, "r001") == mismatch
    assert project_extensions.load_extension(root, "mass-readout", "1.0.0")["validation"] is None

    completed = run(_reference(root, actual))
    assert completed["status"] == "completed", completed
    rid = completed["run_id"]
    assert rid == "r002"
    assert (root / completed["run_record"]).is_file()
    record = project.read_run(root, rid)
    assert record["execution_state"]["state"] == "completed"
    assert completed["validation"]["status"] == "passed"
    assert completed["inputs_sha256"] == {"raw": sha256(observation.read_bytes()).hexdigest()}
    assert read_result(root, rid) == completed

    later = run()
    assert later["status"] == "completed", later
    assert later["validation"] == {"status": "not_performed", "prior_validation_run_id": rid}
    failed = run(_reference(root, actual + 1))
    assert failed["reason"] == "reference_mismatch", failed
    assert project_extensions.load_extension(root, "mass-readout", "1.0.0")["validation"] == completed["validation"]

    (root / completed["raw_output"]).write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="output hash"):
        read_result(root, rid)


def test_returned_interface_or_process_failure_has_run_and_no_pinned_result(tmp_path):
    root = _install(tmp_path)
    (root / "observation.txt").write_text("4", encoding="utf-8")
    reference = _reference(root, 4)
    for i, (config, reason) in enumerate([
        ({"wrong_quantity": True}, "interface_not_direct"), ({"exit": 4}, "extension_process_failed"),
    ], 1):
        path = _write(root / "case.json", _request(root, **config))
        failed = invoke(root, "mass-readout", "1.0.0", path, reference)
        assert (failed["status"], failed["reason"], failed["run_id"]) == ("failed", reason, f"r{i:03d}"), failed
        with pytest.raises(ValueError, match="published extension result"):
            read_result(root, failed["run_id"])
    assert project_extensions.load_extension(root, "mass-readout", "1.0.0")["validation"] is None
