"""Invoke a project extension through the recorded local run workflow."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Lock

from . import project
from .quantity_interface import check_interface


_CONTEXT = ("frame", "region", "orientation", "reference", "time", "operating_state", "temperature_kind")
_CAPTURE = Lock()
_WALL_SECONDS = 120


class _PortMismatch(ValueError):
    def __init__(self, stage, port, comparison):
        super().__init__(f"{stage} port {port!r} requires a direct quantity interface")
        self.stage, self.port, self.comparison = stage, port, comparison


def _sha(data):
    return sha256(data).hexdigest()


def _digest(path):
    hasher = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _no_constant(value):
    raise ValueError(f"Non-finite JSON constant: {value}")


def _load(data):
    return json.loads(data.decode("utf-8-sig"), parse_constant=_no_constant)


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _atomic(path, data):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _project_file(root, supplied):
    path = Path(supplied)
    if path.is_absolute():
        path = path.resolve()
        if not path.is_relative_to(root):
            raise ValueError("File is outside the extension project")
        path = path.relative_to(root)
    return project.resolve_path(root, path.as_posix())


def _ports(value, names, label):
    if not isinstance(value, dict) or value.keys() != names:
        raise ValueError(f"{label} must have exactly the declared ports")
    return value


def _declared(manifest_quantity, actual):
    if not isinstance(actual, dict):
        raise ValueError("Each quantity descriptor must be an object")
    return {"source": "Registered extension port declaration",
            **{key: actual[key] for key in _CONTEXT if key in actual}, **manifest_quantity}


def _direct(producer, consumer, stage, port):
    comparison = check_interface({"producer": producer, "consumer": consumer})
    if comparison["status"] != "direct" or comparison.get("path_ready") is not True:
        raise _PortMismatch(stage, port, comparison)


def _request(root, request_path, manifest):
    data = _project_file(root, request_path).read_bytes()
    request = _load(data)
    if (not isinstance(request, dict) or request.keys() - {"inputs", "outputs", "config"}
            or not isinstance(request.get("config", {}), dict)):
        raise ValueError("Request must contain inputs, outputs and an optional config object")
    inputs = _ports(request.get("inputs"), manifest["inputs"].keys(), "Request inputs")
    outputs = _ports(request.get("outputs"), manifest["outputs"].keys(), "Requested outputs")
    files = {}
    for name, item in inputs.items():
        if not isinstance(item, dict) or item.keys() != {"file", "quantity"} or not isinstance(item["file"], str):
            raise ValueError(f"Input port {name!r} needs a project-relative file and quantity")
        actual = item["quantity"]
        _direct(actual, _declared(manifest["inputs"][name], actual), "input", name)
        source = project.resolve_path(root, item["file"])
        if not source.is_file():
            raise ValueError(f"Input port {name!r} does not point to a regular file")
        files[name] = source
    for name, actual in outputs.items():
        _direct(_declared(manifest["outputs"][name], actual), actual, "requested_output", name)
    _json(request)
    return request, _sha(data), files


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _reference(root, path, ports):
    data = _project_file(root, path).read_bytes()
    reference = _load(data)
    if (not isinstance(reference, dict) or reference.keys() != {"source", "method", "values"}
            or any(not isinstance(reference[key], str) or not reference[key].strip() for key in ("source", "method"))):
        raise ValueError("Reference needs a source, method and values")
    values = _ports(reference["values"], ports, "Reference values")
    for name, item in values.items():
        if (not isinstance(item, dict) or item.keys() != {"value", "abs_tol"} or not _finite(item["value"])
                or not _finite(item["abs_tol"]) or item["abs_tol"] < 0):
            raise ValueError(f"Reference port {name!r} needs a finite value and a nonnegative finite abs_tol")
    return reference, _sha(data)


def _copy_input(source, target):
    hasher = sha256()
    if source.resolve() != source or not source.is_file():
        raise ValueError("The project input path changed before staging")
    with source.open("rb") as original, target.open("xb") as copy:
        original_stat = os.fstat(original.fileno())
        for chunk in iter(lambda: original.read(1024 * 1024), b""):
            hasher.update(chunk)
            copy.write(chunk)
        final_stat = os.fstat(original.fileno())
        if (original_stat.st_size, original_stat.st_mtime_ns) != (final_stat.st_size, final_stat.st_mtime_ns):
            raise ValueError("Input changed while it was staged")
    return hasher.hexdigest()


def _stage(root, request, files, entrypoint):
    area = project.resolve_path(root, "simulation_setup")
    area.mkdir(parents=True, exist_ok=True)
    stage = Path(mkdtemp(dir=area, prefix="ext-"))
    entry = stage / "entry.py"
    entry.write_bytes(entrypoint)
    staged_inputs, input_hashes, tracked = {}, {}, {"entry.py": _sha(entrypoint)}
    for i, (name, source) in enumerate(files.items()):
        staged_name = f"input-{i:03d}{source.suffix if len(source.suffix) <= 12 else ''}"
        checksum = _copy_input(source, stage / staged_name)
        input_hashes[name] = tracked[staged_name] = checksum
        staged_inputs[name] = {"file": staged_name, "quantity": request["inputs"][name]["quantity"]}
    staged_request = _json({"inputs": staged_inputs, "outputs": request["outputs"], "config": request.get("config", {})})
    (stage / "request.json").write_bytes(staged_request)
    tracked["request.json"] = _sha(staged_request)
    return stage, input_hashes, tracked


def _run(root, stage, tracked):
    from . import local_cli

    case = stage.relative_to(root).as_posix()
    args = ["run", "--project", str(root), "--cwd", case, "--cores", "1", "--wall-seconds", str(_WALL_SECONDS)]
    for name in tracked:
        args.extend(["--input", f"{case}/{name}"])
    args.extend(["--", sys.executable, "-I", "-B", "entry.py", "request.json", "result.json"])
    output = io.StringIO()
    error = None
    try:
        with _CAPTURE, redirect_stdout(output):
            status = local_cli.main(args)
    except (OSError, ValueError, RuntimeError, SystemExit) as caught:
        status, error = 1, str(caught)
    for line in output.getvalue().splitlines():
        if re.fullmatch(r"r[0-9]{3,}", line):
            run = project.read_run(root, line)
            if run["case_path"] == case:
                return status, run, error
    return status, None, error


def _outputs(stage, tracking, desired):
    for name, checksum in tracking.items():
        path = stage / name
        if path.resolve() != path or not path.is_file() or _digest(path) != checksum:
            raise ValueError("A staged input changed during execution")
    output = stage / "result.json"
    if output.resolve() != output or not output.is_file():
        raise ValueError("Extension result must be a regular file in the run directory")
    data = output.read_bytes()
    result = _load(data)
    if not isinstance(result, dict) or result.keys() != {"outputs"}:
        raise ValueError("Extension result must be an object containing outputs")
    outputs = _ports(result["outputs"], desired.keys(), "Extension results")
    for port, item in outputs.items():
        if not isinstance(item, dict) or item.keys() != {"value", "quantity"} or not _finite(item["value"]):
            raise ValueError(f"Output port {port!r} needs a finite scalar and quantity")
        _direct(item["quantity"], desired[port], "returned_output", port)
    return outputs, data


def _failed(reason, run_id=None, **details):
    return {"status": "failed", "run_id": run_id, "reason": reason, **details}


def _publish(root, run, result, raw):
    identifier = run["run_id"]
    directory = f"result/{identifier}"
    for name, data, kind in (("extension-output.json", raw, "extension_output"),
                             ("extension.json", _json(result), "extension_result")):
        location = f"{directory}/{name}"
        _atomic(project.resolve_path(root, location), data)
        run["artifacts"].append({"path": location, "kind": kind, "media_type": "application/json",
                                 "run_id": identifier, "label": kind, "sha256": _sha(data)})
        if kind == "extension_result":
            run["extension_result"] = {"path": location, "sha256": _sha(data)}
    project.save_run(root, run)


def invoke(root, extension_id, version, request_path, reference_path=None):
    """Invoke an approved local extension through the standard durable run entrypoint."""
    from .project_extensions import _within_tolerance, load_extension, save_validation

    root = Path(root).resolve()
    try:
        extension = load_extension(root, extension_id, version)
        request, request_sha256, files = _request(root, request_path, extension["manifest"])
        prior = extension.get("validation")
        reference = reference_sha256 = None
        if reference_path is not None:
            reference, reference_sha256 = _reference(root, reference_path, request["outputs"].keys())
        elif not prior or prior.get("status") != "passed" or prior.get("extension_sha256") != extension["extension_sha256"]:
            return {"status": "blocked", "reason": "validation_required"}
    except _PortMismatch as error:
        return {"status": "blocked", "reason": "interface_not_direct", "stage": error.stage,
                "port": error.port, "interface": error.comparison}
    except (TypeError, ValueError, OSError) as error:
        return {"status": "blocked", "reason": "invalid_request", "message": str(error)}

    run = None
    try:
        stage, inputs_sha256, tracked = _stage(root, request, files, extension["entrypoint_bytes"])
        code, run, launch_error = _run(root, stage, tracked)
        rid = run["run_id"] if run else None
        if code != 0 or not run or run.get("execution_state", {}).get("state") != "completed":
            return _failed("extension_process_failed", rid, exit_code=code, message=launch_error)
        outputs, raw = _outputs(stage, tracked, request["outputs"])
    except _PortMismatch as error:
        return _failed("interface_not_direct", run["run_id"], stage=error.stage, port=error.port,
                       interface=error.comparison)
    except (TypeError, ValueError, OSError) as error:
        return _failed("invalid_extension_output" if run else "extension_staging_failed",
                       run["run_id"] if run else None, message=str(error))

    pin = dict(schema_version=1, extension_id=extension_id, version=version,
               extension_sha256=extension["extension_sha256"], run_id=rid, request_sha256=request_sha256,
               inputs_sha256=inputs_sha256, output_sha256=_sha(raw))
    result = dict(pin, status="completed", outputs=outputs, result=f"result/{rid}/extension.json",
                  raw_output=f"result/{rid}/extension-output.json", run_record=f".navifield/runs/{rid}/manifest.json")
    validation = None
    if reference is None:
        result["validation"] = {"status": "not_performed", "prior_validation_run_id": prior["run_id"]}
    else:
        values = {port: item["value"] for port, item in outputs.items()}
        unmatched = [port for port, target in reference["values"].items()
                     if not _within_tolerance(values[port], target["value"], target["abs_tol"])]
        result["reference_sha256"] = reference_sha256
        if unmatched:
            result.update(status="failed", reason="reference_mismatch", validation={
                "status": "failed", "ports_outside_tolerance": unmatched, "reference": reference,
            })
        else:
            validation = result["validation"] = dict(pin, values=values, reference=reference, status="passed")
    try:
        _publish(root, run, result, raw)
    except (ValueError, OSError) as error:
        return _failed("result_publication_failed", rid, message=str(error))
    if validation is not None and prior is None:
        try:
            save_validation(root, extension_id, version, validation)
        except (ValueError, OSError) as error:
            try:
                current = load_extension(root, extension_id, version)
                registry_pass = (current["extension_sha256"] == extension["extension_sha256"]
                                 and (current.get("validation") or {}).get("status") == "passed")
            except (ValueError, OSError):
                registry_pass = False
            if not registry_pass:
                return _failed("validation_registration_failed", rid, result=result["result"], message=str(error))
    return result


def read_result(root, run_id):
    """Read an intact extension result by its existing run identifier."""
    root = Path(root).resolve()
    run = project.read_run(root, run_id)
    pin = run.get("extension_result")
    path = f"result/{run_id}/extension.json"
    if not pin or pin.get("path") != path:
        raise ValueError("Run does not contain a published extension result")
    data = project.resolve_path(root, path).read_bytes()
    if _sha(data) != pin.get("sha256"):
        raise ValueError("Extension result metadata hash mismatch")
    result = _load(data)
    raw_path = f"result/{run_id}/extension-output.json"
    if result.get("run_id") != run_id or result.get("result") != path or result.get("raw_output") != raw_path:
        raise ValueError("Extension result is not bound to this run")
    raw = project.resolve_path(root, raw_path).read_bytes()
    if _sha(raw) != result.get("output_sha256") or _load(raw).get("outputs") != result.get("outputs"):
        raise ValueError("Extension output hash or readback mismatch")
    return result
