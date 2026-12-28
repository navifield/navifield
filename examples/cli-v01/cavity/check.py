"""Check both Re=1000 cavity centrelines against Ghia and verify the velocity slice."""

import argparse
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re

from benchmark import (
    HORIZONTAL_PROFILE,
    LID_SPEED_M_S,
    MAX_ABS_ERROR,
    MID_PLANE_M,
    PROBE_POSITIONS,
    VERTICAL_PROFILE,
)

_TIME = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_VECTOR = re.compile(r"\(([^()]*)\)")
_PROBE_HEADER = re.compile(r"#\s*Probe\s+(\d+)\s*(\([^()]*\))\s*")


def _time(name):
    if not _TIME.fullmatch(name) or not math.isfinite(float(name)):
        raise ValueError(f"Invalid OpenFOAM time: {name}")
    return Decimal(name)


def _vector(value):
    vector = tuple(map(float, value.split()))
    if len(vector) != 3 or not all(map(math.isfinite, vector)):
        raise ValueError("Expected a finite three-component velocity vector")
    return vector


def _read_probe_row(data, field_time, *, verify_locations):
    locations = {}
    match = None
    last_time = None
    for number, row in enumerate(data.decode("utf-8").splitlines(), start=1):
        row = row.strip()
        if row.startswith("#"):
            header = _PROBE_HEADER.fullmatch(row)
            if header:
                index = int(header[1])
                if index in locations:
                    raise ValueError(f"Duplicate cavity probe index {index}")
                locations[index] = _vector(header[2][1:-1])
            continue
        if not row:
            continue
        time_text, payload = row.split(maxsplit=1)
        last_time = _time(time_text)
        if last_time == field_time:
            if match is not None:
                raise ValueError(f"Multiple cavity probe rows at field time {field_time}")
            match = time_text, payload, number
    if match is None or (not verify_locations and last_time != field_time):
        raise ValueError(f"Cavity probe time does not match field time {field_time} (last row {last_time})")
    if verify_locations or locations:
        if locations != dict(enumerate(PROBE_POSITIONS)):
            raise ValueError("Cavity probe coordinates and order must match the 30 Ghia reference points")
    time_text, payload, number = match
    values = _VECTOR.findall(payload)
    if len(values) != len(PROBE_POSITIONS) or _VECTOR.sub("", payload).strip():
        raise ValueError("Expected 30 interior probe vectors at the selected field time")
    return time_text, [_vector(value) for value in values], number


def _latest_u(paths):
    candidates = [(_time(path.parent.name), path) for path in paths
                  if path.is_file() and _TIME.fullmatch(path.parent.name)]
    if not candidates:
        raise ValueError("No numeric time directory contains a velocity U file")
    return max(candidates)[1]


def _boundaries(data):
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", data.decode("utf-8"), flags=re.S)
    _, _, boundary = text.partition("boundaryField")
    blocks = dict(re.findall(r"(\w+)\s*\{([^{}]*)\}", boundary, re.S))

    def check_patch(name, vector, *, allow_no_slip=False):
        block = blocks.get(name, "")
        patch_type = re.search(r"\btype\s+(\w+)\s*;", block)
        value_entry = re.search(r"\bvalue\s+([^;]+);", block)
        if patch_type is None:
            return False
        if allow_no_slip and patch_type[1] == "noSlip" and value_entry is None:
            return True
        allowed = ("fixedValue", "noSlip") if allow_no_slip else ("fixedValue",)
        if patch_type[1] not in allowed or value_entry is None:
            return False
        uniform = re.fullmatch(r"uniform\s*\(([^()]*)\)\s*", value_entry[1])
        return uniform is not None and _vector(uniform[1]) == vector

    return {
        "movingWall": check_patch("movingWall", (LID_SPEED_M_S, 0, 0)),
        "fixedWalls": check_patch("fixedWalls", (0, 0, 0), allow_no_slip=True),
    }


def _profile(vectors, reference, offset, component):
    samples = []
    for index, (_, expected) in enumerate(reference, start=offset):
        normalized = vectors[index][component] / LID_SPEED_M_S
        difference = abs(Decimal(str(normalized)) - Decimal(str(expected)))
        samples.append({
            "xyz_m": PROBE_POSITIONS[index],
            "normalized_velocity": normalized,
            "reference": expected,
            "absolute_error": float(difference),
        })
    return samples


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _run_sources(root, rid, time_name, report_path):
    from navifield.project import resolve_path
    from navifield.run_sources import probe_archive, velocity_archive

    retained = velocity_archive(root, rid, time_name)
    if retained is None:
        raise ValueError(f"Run {rid} has no verified velocity U at time {time_name}")
    probe = probe_archive(root, rid, "cavityProbes")
    if probe is None:
        raise ValueError(f"Run {rid} has no verified cavity probe table")
    base = resolve_path(root, retained["path"])
    field = base / time_name / "U"
    report = resolve_path(root, report_path)
    info = json.loads(report.read_text(encoding="utf-8"))
    report_dir = resolve_path(root, f"report/{rid}")
    if (not report.is_relative_to(report_dir) or not isinstance(info, dict)
            or info.get("run_id") != rid or info.get("time_directory") != time_name
            or info.get("source_kind") != "run_output"
            or info.get("source_path") != retained["path"]
            or info.get("produced_by_run_verified") is not True
            or info.get("field") != "U" or info.get("u_sha256") != retained["u_sha256"]):
        raise ValueError("Velocity report must match the verified cavity run, field and write time")
    if (info.get("section_axis") != "z"
            or info.get("section_position_mesh_units") != MID_PLANE_M):
        raise ValueError("Velocity report must show the cavity mid-plane at z=0.005 m")
    figure_name = info.get("figure")
    if not isinstance(figure_name, str):
        raise ValueError("Velocity report has no retained section image")
    figure = resolve_path(root, figure_name)
    if not figure.is_relative_to(report_dir) or _sha(figure.read_bytes()) != info.get("figure_sha256"):
        raise ValueError("Velocity report image does not match its recorded SHA-256")
    probe_sha = retained["files"][probe.relative_to(base).as_posix()]
    return field, probe, retained["u_sha256"], probe_sha


def check(root, *, rid=None, time_name=None, field_report=None):
    if rid is not None:
        if _time(time_name) <= 0:
            raise ValueError("Select a positive cavity write time from this solve")
        field, probe, u_expected, probe_expected = _run_sources(root, rid, time_name, field_report)
    else:
        field = _latest_u(root.glob("*/U"))
        probe = _latest_u((root / "postProcessing" / "cavityProbes").glob("*/U"))
        time_name = field.parent.name
        u_expected = probe_expected = None
    field_bytes = field.read_bytes()
    field_sha = _sha(field_bytes)
    if u_expected is not None and field_sha != u_expected:
        raise ValueError("Archived cavity velocity U changed after source verification")
    probe_bytes = probe.read_bytes()
    probe_sha = _sha(probe_bytes)
    if probe_expected is not None and probe_sha != probe_expected:
        raise ValueError("Archived cavity probe table changed after source verification")
    probe_time, vectors, row = _read_probe_row(probe_bytes, _time(time_name), verify_locations=rid is not None)
    profiles = {
        "Ux_over_lid_along_vertical_centreline": _profile(vectors, VERTICAL_PROFILE, 0, 0),
        "Uy_over_lid_along_horizontal_centreline": _profile(vectors, HORIZONTAL_PROFILE, len(VERTICAL_PROFILE), 1),
    }
    worst = max(point["absolute_error"] for profile in profiles.values() for point in profile)
    walls = _boundaries(field_bytes)
    return {
        "passed": worst <= MAX_ABS_ERROR and all(walls.values()),
        "run_id": rid,
        "same_run_verified": rid is not None,
        "field_time": time_name,
        "field_path": field.relative_to(root).as_posix(),
        "u_sha256": field_sha,
        "velocity_report_details": field_report,
        "probe_time": probe_time,
        "probe_path": probe.relative_to(root).as_posix(),
        "probe_sha256": probe_sha,
        "probe_row": row,
        "limit": MAX_ABS_ERROR,
        "max_abs_error_over_lid": worst,
        "interior_points": len(PROBE_POSITIONS),
        "boundary_points": 4,
        "boundary_valid": all(walls.values()),
        "boundary_patches": walls,
        "profiles": profiles,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Project root with --run, or a standalone case directory")
    parser.add_argument("--run", metavar="RID", help="Check archived outputs from this solve")
    parser.add_argument("--time", help="Exact archived OpenFOAM time directory")
    parser.add_argument("--field-report", help="Project-relative details JSON returned by report --velocity-time")
    parser.add_argument("--json", action="store_true", help="Include each probe result and its reference value")
    args = parser.parse_args(argv)
    if args.run and not (args.time and args.field_report):
        parser.error("--run requires --time and --field-report")
    if not args.run and (args.time or args.field_report):
        parser.error("--time and --field-report require --run")
    try:
        result = check(args.path.resolve(), rid=args.run, time_name=args.time, field_report=args.field_report)
    except (OSError, ValueError, ImportError) as error:
        parser.exit(1, f"Cavity check failed: {error}\n")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        keys = ("max_abs_error_over_lid", "interior_points", "boundary_points", "boundary_valid",
                "probe_time", "field_time", "limit", "run_id", "same_run_verified")
        print("; ".join(f"{key}={result[key]}" for key in keys))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
