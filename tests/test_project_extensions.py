"""Contract tests for inert, project-local extension storage."""

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import pytest

from navifield import project_extensions as store


_CODE = b"raise AssertionError('storage must never run the entrypoint')\r\n"


def _write_json(path, data):
    path.write_bytes(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8") + b"\n")


def _manifest():
    port = {
        "quantity_id": "instrument_temperature",
        "definition": "Recorded absolute temperature at the instrument port.",
        "dimension": {"K": 1},
        "unit": "°C",
        "rank": "scalar",
        "basis": "point",
        "temperature_kind": "absolute",
    }
    return {
        "schema_version": 1,
        "id": "temperature-reader",
        "version": "1.2.0",
        "title": "Temperature reader",
        "entrypoint": "reduce.py",
        "targets": ["Instrument probe", "探头温度"],
        "applicability": "Recorded measurements at the documented point.",
        "dependencies": ["Python 3"],
        "verification": "Compare with an independent reference record.",
        "inputs": {"sample": deepcopy(port)},
        "outputs": {"reading": deepcopy(port)},
    }


def _bundle(folder, manifest=None, source=_CODE):
    folder.mkdir()
    _write_json(folder / "extension.json", _manifest() if manifest is None else manifest)
    (folder / "reduce.py").write_bytes(source)
    return folder


def _receipt(info):
    manifest = info["manifest"]
    return {
        "schema_version": 1,
        "extension_id": manifest["id"],
        "version": manifest["version"],
        "extension_sha256": info["extension_sha256"],
        "run_id": "r001",
        "request_sha256": "3" * 64,
        "inputs_sha256": dict.fromkeys(manifest["inputs"], "4" * 64),
        "output_sha256": "5" * 64,
        "values": dict.fromkeys(manifest["outputs"], 10.25),
        "reference": {
            "source": "reference/independent.csv#probe-a",
            "method": "Archived independent reading",
            "values": {key: {"value": 10.5, "abs_tol": 0.25} for key in manifest["outputs"]},
        },
        "status": "passed",
    }


def _install(root, source):
    inspected = store.inspect_bundle(source)
    return store.import_bundle(root, source, inspected["bundle_sha256"])


def _load(root):
    return store.load_extension(root, "temperature-reader", "1.2.0")


def test_exact_bytes_transfer_and_discovery_are_inert_and_project_local(tmp_path):
    source = _bundle(tmp_path / "original")
    project_a, project_b = tmp_path / "publisher", tmp_path / "reader"
    project_a.mkdir()
    project_b.mkdir()
    assert store.find_extensions(project_b, "Instrument probe") == []
    assert list(project_b.iterdir()) == []

    original = store.inspect_bundle(source)
    assert original["validation"] is None
    assert original == _install(project_a, source)
    assert _load(project_a)["entrypoint_bytes"] == _CODE
    assert store.find_extensions(project_a, "probe") == []
    unverified = store.find_extensions(project_a, "  INSTRUMENT PROBE  ")[0]
    assert unverified["validation_status"] == "unverified"
    assert unverified["source_kind"] == "project_extension"
    assert unverified["requested_target_validated"] is False
    assert "entrypoint_bytes" not in unverified
    with pytest.raises(ValueError, match="requires a passing"):
        store.export_bundle(project_a, "temperature-reader", "1.2.0", tmp_path / "not-exported")
    assert not (tmp_path / "not-exported").exists()

    passed = _receipt(original)
    store.save_validation(project_a, "temperature-reader", "1.2.0", passed)
    store.save_validation(project_a, "temperature-reader", "1.2.0", deepcopy(passed))
    stored = _load(project_a)
    assert stored["extension_sha256"] == original["extension_sha256"]
    assert stored["bundle_sha256"] != original["bundle_sha256"]
    assert stored["validation"] == passed
    exported = tmp_path / "exported"
    exported_info = store.export_bundle(project_a, "temperature-reader", "1.2.0", exported)
    assert set(p.name for p in exported.iterdir()) == {"extension.json", "reduce.py", "validation.json"}
    assert (exported / "reduce.py").read_bytes() == _CODE
    assert (exported / "extension.json").read_bytes() == (source / "extension.json").read_bytes()
    assert exported_info == store.inspect_bundle(exported)
    assert store.import_bundle(project_b, exported, exported_info["bundle_sha256"].upper()) == exported_info
    assert _load(project_b) == stored
    for alias in ("TEMPERATURE-READER", "探头温度", "reading", "INSTRUMENT_TEMPERATURE",
                  "RECORDED ABSOLUTE TEMPERATURE AT THE INSTRUMENT PORT."):
        assert store.find_extensions(project_b, alias) == [{
            **exported_info, "source_kind": "project_extension",
            "validation_status": "verified", "requested_target_validated": False,
        }]
    second_export = tmp_path / "re-exported"
    assert store.export_bundle(project_b, "temperature-reader", "1.2.0", second_export) == exported_info
    assert (exported / "validation.json").read_bytes() == (second_export / "validation.json").read_bytes()


def test_reject_wrong_hash_before_creating_metadata(tmp_path):
    source = _bundle(tmp_path / "original")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        store.import_bundle(tmp_path, source, "2" * 64)
    assert not (tmp_path / ".navifield").exists()


def test_refuse_replacing_code_or_a_passing_receipt_with_same_version(tmp_path):
    source = _bundle(tmp_path / "original")
    first = _install(tmp_path, source)
    alternate = _bundle(tmp_path / "changed", source=b"pass\n")
    with pytest.raises(ValueError, match="cannot replace an installed"):
        _install(tmp_path, alternate)
    original = _receipt(first)
    store.save_validation(tmp_path, "temperature-reader", "1.2.0", original)
    alternate = original | {"run_id": "r002"}
    with pytest.raises(ValueError, match="cannot replace the installed passing"):
        store.save_validation(tmp_path, "temperature-reader", "1.2.0", alternate)
    _write_json(source / "validation.json", alternate)
    with pytest.raises(ValueError, match="cannot replace the installed passing"):
        _install(tmp_path, source)
    assert _load(tmp_path)["entrypoint_bytes"] == _CODE
    assert _load(tmp_path)["validation"] == original


@pytest.mark.parametrize(("field", "value"), [
    ("status", "failed"),
    ("version", "1.3.0"),
    ("extension_sha256", "1" * 64),
    ("inputs_sha256", {"extra": "2" * 64}),
    ("request_sha256", "not a hash"),
    ("values", {"reading": 10.24}),
    ("values", {"reading": True}),
    ("values", {"reading": float("inf")}),
    ("values", {}),
    ("values", {"other": 10.25}),
])
def test_receipt_requires_exact_identity_ports_hashes_and_passed_comparison(tmp_path, field, value):
    extension = _install(tmp_path, _bundle(tmp_path / "original"))
    invented = _receipt(extension) | {field: value}
    with pytest.raises(ValueError):
        store.save_validation(tmp_path, "temperature-reader", "1.2.0", invented)
    assert _load(tmp_path)["validation"] is None


def test_zero_tolerance_does_not_round_distinct_integers_together(tmp_path):
    extension = _install(tmp_path, _bundle(tmp_path / "original"))
    validation = _receipt(extension)
    validation["values"]["reading"] = (2 ** 53) + 1
    validation["reference"]["values"]["reading"] = {"value": 2 ** 53, "abs_tol": 0}
    with pytest.raises(ValueError, match="did not pass"):
        store.save_validation(tmp_path, "temperature-reader", "1.2.0", validation)


def test_inspection_rejects_false_passing_receipt_before_import(tmp_path):
    source = _bundle(tmp_path / "original")
    validation = _receipt(store.inspect_bundle(source))
    validation["reference"]["values"]["reading"]["abs_tol"] = -0.25
    _write_json(source / "validation.json", validation)
    with pytest.raises(ValueError, match="did not pass"):
        store.inspect_bundle(source)


@pytest.mark.parametrize(("field", "value"), [
    ("id", "../other"),
    ("version", "1/2"),
    ("entrypoint", "../reduce.py"),
    ("entrypoint", "CON.py"),
    ("entrypoint", "other.py"),
    ("schema_version", True),
    ("targets", []),
    ("dependencies", ["unknown"]),
])
def test_manifest_validates_portable_identity_and_required_metadata(tmp_path, field, value):
    source = _bundle(tmp_path / "original", _manifest() | {field: value})
    with pytest.raises(ValueError):
        store.inspect_bundle(source)


@pytest.mark.parametrize(("field", "value"), [
    ("unit", "Pa"),
    ("temperature_kind", "difference"),
    ("rank", True),
    ("basis", "unknown"),
])
def test_manifest_rejects_conflicting_or_invalid_static_ports(tmp_path, field, value):
    manifest = _manifest()
    manifest["outputs"]["reading"][field] = value
    source = _bundle(tmp_path / "original", manifest)
    with pytest.raises(ValueError, match=r"outputs\.reading"):
        store.inspect_bundle(source)


def test_manifest_rejects_undeclared_files_and_duplicate_json_keys(tmp_path):
    source = _bundle(tmp_path / "original")
    (source / "other.py").write_bytes(b"pass\n")
    with pytest.raises(ValueError, match="only"):
        store.inspect_bundle(source)
    (source / "other.py").unlink()
    (source / "extension.json").write_text('{"entrypoint": "reduce.py","entrypoint":"other.py"}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        store.inspect_bundle(source)


def test_tamper_disables_load_and_target_discovery(tmp_path):
    _install(tmp_path, _bundle(tmp_path / "original"))
    where = tmp_path / ".navifield" / "extensions" / "temperature-reader" / "1.2.0"
    (where / "reduce.py").write_bytes(b"pass\n")
    with pytest.raises(ValueError, match="content changed"):
        _load(tmp_path)
    with pytest.raises(ValueError, match="content changed"):
        store.find_extensions(tmp_path, "Instrument probe")


def test_tampering_validation_even_with_passing_values_is_rejected(tmp_path):
    extension = _install(tmp_path, _bundle(tmp_path / "original"))
    store.save_validation(tmp_path, "temperature-reader", "1.2.0", _receipt(extension))
    folder = tmp_path / ".navifield" / "extensions" / "temperature-reader" / "1.2.0"
    sidecar = folder / ".validation.json"
    data = json.loads(sidecar.read_bytes())
    data["text"] += "\n"
    _write_json(sidecar, data)
    with pytest.raises(ValueError, match="validation content changed"):
        _load(tmp_path)


def _link(path, target, *, directory=False):
    try:
        path.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"symlink creation unavailable: {error}")


def test_reject_symlink_to_external_entry_and_source_ancestor(tmp_path):
    source = _bundle(tmp_path / "bundle")
    external = tmp_path / "external.py"
    external.write_bytes(b"pass\n")
    (source / "reduce.py").unlink()
    _link(source / "reduce.py", external)
    with pytest.raises(ValueError, match="links"):
        store.inspect_bundle(source)
    alias = tmp_path / "source-alias"
    _link(alias, source, directory=True)
    with pytest.raises(ValueError, match="links"):
        store.inspect_bundle(alias)


def test_project_symlink_does_not_create_an_external_store(tmp_path):
    source = _bundle(tmp_path / "original")
    project, outside = tmp_path / "project", tmp_path / "outside"
    project.mkdir()
    outside.mkdir()
    _link(project / ".navifield", outside, directory=True)
    with pytest.raises(ValueError, match="links"):
        _install(project, source)
    assert not list(outside.iterdir())


def test_concurrent_reimports_only_publish_one_complete_version(tmp_path):
    original = _bundle(tmp_path / "original")
    info = store.inspect_bundle(original)

    def install(_):
        return store.import_bundle(tmp_path, original, info["bundle_sha256"])

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert list(executor.map(install, range(4))) == [info] * 4
    assert _load(tmp_path)["entrypoint_bytes"] == _CODE
