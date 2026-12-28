"""Inspect and store portable project extensions as inert, hash-bound files."""

from __future__ import annotations

from fractions import Fraction
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile

from . import quantity_interface


_MANIFEST = "extension.json"
_VALIDATION = "validation.json"
_PIN = ".extension-sha256"
_STORED_VALIDATION = ".validation.json"
_STAGE_PREFIX = ".extension-stage-"
_HASH_DOMAIN = b"navifield/project-extension/v1\0"
_MANIFEST_FIELDS = {
    "schema_version", "id", "version", "title", "entrypoint", "targets", "applicability",
    "dependencies", "verification", "inputs", "outputs",
}
_REQUIRED_PORT = {"quantity_id", "definition", "dimension", "unit", "rank", "basis"}
_OPTIONAL_PORT = {"frame", "region", "orientation", "reference", "time", "operating_state", "temperature_kind"}
_RECEIPT_FIELDS = {
    "schema_version", "extension_id", "version", "extension_sha256", "run_id",
    "request_sha256", "inputs_sha256", "output_sha256", "values", "reference", "status",
}
_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
_DIGEST = re.compile(r"[0-9a-fA-F]{64}")
_DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def _component(value, field):
    if (not isinstance(value, str) or _COMPONENT.fullmatch(value) is None
            or value.endswith(".") or value.split(".")[0].casefold() in _DEVICES):
        raise ValueError(f"invalid {field}: expected a portable single name")
    return value


def _hash(value, field):
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        raise ValueError(f"invalid {field}: expected a SHA-256 digest")
    return value.lower()


def _text(value, field):
    if not quantity_interface._text(value):
        raise ValueError(f"{field} must be known, non-empty text")


def _text_list(value, field, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{field} must be a list of text entries")
    for item in value:
        _text(item, field)


def _object(value, required, optional, field):
    if not isinstance(value, dict) or required - value.keys() or value.keys() - required - optional:
        raise ValueError(f"invalid {field} fields")
    return value


def _json(raw, field):
    def unique(pairs):
        value = dict(pairs)
        if len(pairs) != len(value):
            raise ValueError("duplicate JSON key")
        return value

    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"invalid {field}: {error}") from error


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n").encode("utf-8")


def _file_stat(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"links and reparse points are not allowed: {path}")
    return info


def _directory(path, *, create=False):
    if create:
        path.mkdir(exist_ok=True)
    if not stat.S_ISDIR(_file_stat(path).st_mode):
        raise ValueError(f"expected a directory: {path}")
    return path


def _absolute(path):
    path = Path(os.path.abspath(path))
    if os.name == "nt":
        native = str(path)
        if native.startswith("\\\\?\\"):
            return path
        if native.startswith("\\\\.\\"):
            raise ValueError("device paths are not supported for extension storage")
        prefix = "\\\\?\\UNC\\" if native.startswith("\\\\") else "\\\\?\\"
        path = Path(prefix + (native[2:] if native.startswith("\\\\") else native))
    return path


def _existing_directory(path):
    path = _absolute(path)
    for component in reversed(path.parents):
        _directory(component)
    return _directory(path)


def _read(path):
    before = _file_stat(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"expected a regular file: {path}")

    def identity(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        actual = os.fstat(stream.fileno())
        if not stat.S_ISREG(actual.st_mode) or identity(before) != identity(actual):
            raise ValueError(f"file changed while opening: {path}")
        data = stream.read()
        if identity(actual) != identity(os.fstat(stream.fileno())):
            raise ValueError(f"file changed while reading: {path}")
    return data


def _ports(ports, field, *, nonempty=False):
    if not isinstance(ports, dict) or (nonempty and not ports):
        raise ValueError(f"{field} must map port names to static descriptors")
    if len(ports) != len({name.casefold() for name in ports}):
        raise ValueError(f"{field} contains case-conflicting port names")
    for name, raw in ports.items():
        label = f"{field}.{_component(name, 'port name')}"
        port = quantity_interface._clean(_object(raw, _REQUIRED_PORT, _OPTIONAL_PORT, label))
        for key in ("quantity_id", "definition"):
            _text(port[key], f"{label}.{key}")
        if not quantity_interface._describe(port["basis"]):
            raise ValueError(f"invalid {label}.basis")
        dimension = quantity_interface._dimension(port["dimension"])
        unit = quantity_interface._unit(port["unit"])
        if dimension is None or unit is None or unit.dimension != dimension:
            raise ValueError(f"{label} must declare matching known dimension and unit")
        if quantity_interface._rank(port["rank"]) is None:
            raise ValueError(f"invalid {label}.rank")
        for key in (port.keys() & _OPTIONAL_PORT) - {"temperature_kind"}:
            value = port[key]
            if value != "not_applicable" and not quantity_interface._describe(value):
                raise ValueError(f"invalid {label}.{key}")
        if "temperature_kind" in port and (
            dimension != quantity_interface._DIMENSIONS["temperature"]
            or port["temperature_kind"] not in ("absolute", "difference")
        ):
            raise ValueError(f"invalid {label}.temperature_kind")
        if dimension == quantity_interface._DIMENSIONS["temperature"]:
            reasons = []
            quantity_interface._check_temperature(label, port, port.copy(), unit, reasons)
            if any(reason["outcome"] == "incompatible" for reason in reasons):
                raise ValueError(f"{label} has conflicting temperature meaning and unit")


def _manifest(files):
    manifest = _object(_json(files[_MANIFEST], _MANIFEST), _MANIFEST_FIELDS, set(), _MANIFEST)
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("unsupported extension schema_version")
    for key in ("id", "version"):
        _component(manifest[key], key)
    for key in ("title", "applicability", "verification"):
        _text(manifest[key], key)
    _text_list(manifest["targets"], "targets", nonempty=True)
    _text_list(manifest["dependencies"], "dependencies")
    entry = _component(manifest["entrypoint"], "entrypoint")
    if not entry.endswith(".py") or entry not in files or not files[entry]:
        raise ValueError("entrypoint must name a nonempty root .py file")
    _ports(manifest["inputs"], "inputs")
    _ports(manifest["outputs"], "outputs", nonempty=True)
    return manifest


def _finite(value, field):
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"{field} must be a finite number")
    return value


def _within_tolerance(value, reference, tolerance):
    """Compare declared finite JSON numbers without rounding large integer observations."""
    return tolerance >= 0 and abs(Fraction(str(value)) - Fraction(str(reference))) <= Fraction(str(tolerance))


def _receipt(value, manifest, extension_hash):
    record = _object(value, _RECEIPT_FIELDS, set(), _VALIDATION)
    if type(record["schema_version"]) is not int or record["schema_version"] != 1:
        raise ValueError("unsupported validation schema_version")
    if (record["extension_id"] != manifest["id"] or record["version"] != manifest["version"]
            or _hash(record["extension_sha256"], "extension_sha256") != extension_hash):
        raise ValueError("validation does not match the installed extension identity")
    if record["status"] != "passed":
        raise ValueError("validation must report a passed independent check")
    _component(record["run_id"], "run_id")
    for key in ("request_sha256", "output_sha256"):
        _hash(record[key], key)
    inputs, outputs = set(manifest["inputs"]), set(manifest["outputs"])
    for value in _object(record["inputs_sha256"], inputs, set(), "inputs_sha256").values():
        _hash(value, "input SHA-256")
    expected = _object(record["reference"], {"source", "method", "values"}, set(), "reference")
    for key in ("source", "method"):
        _text(expected[key], f"reference.{key}")
    checks = _object(expected["values"], outputs, set(), "reference.values")
    observations = _object(record["values"], outputs, set(), "values")
    for name, value in observations.items():
        check = _object(checks[name], {"value", "abs_tol"}, set(), f"reference.values.{name}")
        value = _finite(value, f"values.{name}")
        reference = _finite(check["value"], f"reference.values.{name}.value")
        tolerance = _finite(check["abs_tol"], f"reference.values.{name}.abs_tol")
        if not _within_tolerance(value, reference, tolerance):
            raise ValueError(f"validation did not pass reference tolerance for {name}")
    return record


def _digest(files):
    digest = sha256(_HASH_DOMAIN)
    for name, payload in sorted(files.items()):
        encoded = name.encode("utf-8")
        for chunk in (encoded, payload):
            digest.update(len(chunk).to_bytes(8, "big"))
            digest.update(chunk)
    return digest.hexdigest()


def _summarize(files):
    manifest = _manifest(files)
    entry = manifest["entrypoint"]
    allowed = {_MANIFEST, entry, _VALIDATION}
    if files.keys() - allowed:
        raise ValueError("extension bundle must contain only extension.json, its entrypoint and optional validation.json")
    core = {_MANIFEST: files[_MANIFEST], entry: files[entry]}
    extension_hash = _digest(core)
    validation = _receipt(_json(files[_VALIDATION], _VALIDATION), manifest, extension_hash) if _VALIDATION in files else None
    return {"manifest": manifest, "extension_sha256": extension_hash, "bundle_sha256": _digest(files),
            "validation": validation}


def _source_bundle(folder):
    folder = _existing_directory(folder)
    names = {item.name for item in folder.iterdir()}
    if _MANIFEST not in names:
        raise ValueError("extension.json is required")
    manifest_raw = _read(folder / _MANIFEST)
    manifest = _json(manifest_raw, _MANIFEST)
    entry = _component(manifest.get("entrypoint") if isinstance(manifest, dict) else None, "entrypoint")
    if not entry.endswith(".py") or names - {_MANIFEST, entry, _VALIDATION} or entry not in names:
        raise ValueError("extension bundle must contain only extension.json, its root .py entrypoint and optional validation.json")
    files = {_MANIFEST: manifest_raw, entry: _read(folder / entry)}
    if _VALIDATION in names:
        files[_VALIDATION] = _read(folder / _VALIDATION)
    return files, _summarize(files)


def _store(root, *, create=False):
    root = _existing_directory(root)
    metadata = _directory(root / ".navifield", create=create)
    return _directory(metadata / "extensions", create=create)


def _install_path(root, extension_id, version, *, create=False):
    extension_id = _component(extension_id, "extension id")
    version = _component(version, "extension version")
    parent = _directory(_store(root, create=create) / extension_id.casefold(), create=create)
    return parent / version.casefold()


def _load(path, extension_id=None, version=None):
    _directory(path)
    manifest_raw = _read(path / _MANIFEST)
    manifest = _json(manifest_raw, _MANIFEST)
    entry = _component(manifest.get("entrypoint") if isinstance(manifest, dict) else None, "entrypoint")
    names = {item.name for item in path.iterdir()}
    if (not entry.endswith(".py") or entry not in names
            or names - {_PIN, _MANIFEST, entry, _STORED_VALIDATION}):
        raise ValueError(f"invalid installed extension files: {path}")
    files = {_MANIFEST: manifest_raw, entry: _read(path / entry)}
    pin = _hash(_read(path / _PIN).decode("ascii").strip(), "installed extension SHA-256")
    if _digest(files) != pin:
        raise ValueError(f"installed extension content changed: {path}")
    if _STORED_VALIDATION in names:
        stored = _object(_json(_read(path / _STORED_VALIDATION), _STORED_VALIDATION),
                         {"bundle_sha256", "text"}, set(), _STORED_VALIDATION)
        if not isinstance(stored["text"], str):
            raise ValueError("stored validation must contain its original UTF-8 text")
        files[_VALIDATION] = stored["text"].encode("utf-8")
        if _digest(files) != _hash(stored["bundle_sha256"], "stored bundle SHA-256"):
            raise ValueError(f"installed validation content changed: {path}")
    result = _summarize(files)
    identity = result["manifest"]
    if ((extension_id is not None and identity["id"] != extension_id)
            or (version is not None and identity["version"] != version)
            or path.name != identity["version"].casefold()
            or path.parent.name != identity["id"].casefold()):
        raise ValueError("installed extension directory identity does not match its manifest")
    return files, result


def _validation_record(files, bundle_hash):
    return _encode({"bundle_sha256": bundle_hash, "text": files[_VALIDATION].decode("utf-8")})


def _publish_directory(path, files):
    # Stage on the same volume, then publish the complete directory in one rename.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=_STAGE_PREFIX) as staging:
        folder = Path(staging)
        for name, content in files.items():
            (folder / name).write_bytes(content)
        if os.path.lexists(path):
            raise FileExistsError(path)
        folder.rename(path)


def _attach(path, files, summary):
    # A separate staged file makes adding the single passing receipt atomic.
    target = path / _STORED_VALIDATION
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=_STAGE_PREFIX) as staging:
        pending = Path(staging) / _STORED_VALIDATION
        pending.write_bytes(_validation_record(files, summary["bundle_sha256"]))
        try:
            if os.name == "nt":
                pending.rename(target)  # Windows rename refuses an existing destination.
            else:
                os.link(pending, target)  # A no-replace publication on POSIX.
        except FileExistsError:
            return False
    return True


def inspect_bundle(folder):
    """Check a portable directory without opening the declared evidence sources or running code."""
    return _source_bundle(folder)[1]


def import_bundle(root, folder, expected_sha256):
    """Install pinned bytes once for an ID/version and optionally attach one passing receipt."""
    expected = _hash(expected_sha256, "expected bundle SHA-256")
    files, incoming = _source_bundle(folder)
    if incoming["bundle_sha256"] != expected:
        raise ValueError("extension bundle SHA-256 mismatch")
    manifest = incoming["manifest"]
    extension_id, version = manifest["id"], manifest["version"]
    destination = _install_path(root, extension_id, version, create=True)
    core = {key: value for key, value in files.items() if key != _VALIDATION}
    core[_PIN] = (incoming["extension_sha256"] + "\n").encode("ascii")
    if _VALIDATION in files:
        core[_STORED_VALIDATION] = _validation_record(files, incoming["bundle_sha256"])
    try:
        _publish_directory(destination, core)
    except OSError:
        if not os.path.lexists(destination):
            raise
        stored, installed = _load(destination, extension_id, version)
        if installed["extension_sha256"] != incoming["extension_sha256"]:
            raise ValueError("cannot replace an installed extension ID/version")
        if _VALIDATION in files:
            if _VALIDATION not in stored and _attach(destination, files, incoming):
                return incoming
            stored, installed = _load(destination, extension_id, version)
            if stored.get(_VALIDATION) != files[_VALIDATION]:
                raise ValueError("cannot replace the installed passing validation receipt")
        return installed
    return incoming


def load_extension(root, extension_id, version):
    """Read and recheck a pinned extension and return the exact entrypoint bytes."""
    files, result = _load(_install_path(root, extension_id, version), extension_id, version)
    return {**result, "entrypoint_bytes": files[result["manifest"]["entrypoint"]]}


def save_validation(root, extension_id, version, receipt):
    """Attach a passing receipt without replacing one from an earlier run."""
    path = _install_path(root, extension_id, version)
    files, installed = _load(path, extension_id, version)
    validated = _receipt(receipt, installed["manifest"], installed["extension_sha256"])
    if installed["validation"] is not None:
        if installed["validation"] == validated:
            return
        raise ValueError("cannot replace the installed passing validation receipt")
    files[_VALIDATION] = _encode(validated)
    if not _attach(path, files, _summarize(files)):
        latest = _load(path, extension_id, version)[1]
        if latest["validation"] != validated:
            raise ValueError("cannot replace the installed passing validation receipt")


def export_bundle(root, extension_id, version, destination):
    """Export the exact installed portable bytes into a new directory."""
    files, result = _load(_install_path(root, extension_id, version), extension_id, version)
    if result["validation"] is None:
        raise ValueError("export requires a passing validation receipt")
    destination = _absolute(destination)
    _existing_directory(destination.parent)
    _publish_directory(destination, files)
    return result


def find_extensions(root, target):
    """Find exact target matches in this project without modifying the store."""
    _text(target, "target")
    target = target.strip().casefold()
    try:
        store = _store(root)
    except FileNotFoundError:
        return []
    found = []
    for extension_dir in sorted(store.iterdir()):
        if extension_dir.name.startswith(_STAGE_PREFIX):
            continue
        _component(extension_dir.name, "stored extension id")
        _directory(extension_dir)
        for version_dir in sorted(extension_dir.iterdir()):
            if version_dir.name.startswith(_STAGE_PREFIX):
                continue
            _component(version_dir.name, "stored extension version")
            _, entry = _load(version_dir)
            manifest = entry["manifest"]
            aliases = {manifest["id"], *manifest["targets"], *manifest["outputs"]}
            for port in manifest["outputs"].values():
                aliases.update((port["quantity_id"], port["definition"]))
            if target in {alias.strip().casefold() for alias in aliases}:
                found.append({**entry, "source_kind": "project_extension",
                              "validation_status": "verified" if entry["validation"] is not None else "unverified",
                              "requested_target_validated": False})
    return found
