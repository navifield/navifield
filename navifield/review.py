"""One Open workflow for input checks, matched evidence and a human-readable report."""

import csv
import json
import os
from contextlib import ExitStack
from pathlib import Path

from . import compare_table, preflight, review_html

_FIELDS = ("group", "left", "right", "keys", "value", "unit", "quantity")


def register(sub):
    parser = sub.add_parser(
        "preflight", help="Inspect local OpenFOAM inputs without running a solver"
    )
    preflight.add_arguments(parser)
    parser = sub.add_parser(
        "review",
        help="Compare two CSV groups with optional OpenFOAM preflight and a combined report",
        description="Choose group, left, right, keys, value, unit and quantity, or reuse a previous report mapping.",
        allow_abbrev=False,
    )
    compare_table.add_arguments(parser, require_mapping=False, require_project=False)
    parser.add_argument(
        "--brief",
        action="store_true",
        help="Return up to 12 rows; preserve full HTML and JSON on disk",
    )
    parser.add_argument(
        "--mesh-counts",
        action="store_true",
        help="With --cases, separate ASCII cell labels and blockMesh estimates",
    )
    parser.add_argument(
        "--cases", type=Path, help="Check this local OpenFOAM tree before comparing"
    )
    parser.add_argument(
        "--out", required=True, type=Path, help="New .html and matching .json file"
    )
    parser.add_argument(
        "--note", default="", help="Context and judgement for this review"
    )
    parser.add_argument(
        "--reuse",
        type=Path,
        help="Read column choices from an earlier review JSON. Always supply fresh inputs and destinations.",
    )


def _mapping(args):
    """Only reuse data selections. Never follow paths or carry forward a prior verdict."""
    if args.reuse is not None:
        saved = json.loads(args.reuse.read_text(encoding="utf-8-sig"))
        if not isinstance(saved, dict) or saved.get("schema") != "navifield.review/1":
            raise ValueError("Expected a navifield.review/1 record")
        old = saved["comparison"]
        if (
            not isinstance(old, dict)
            or old.get("status") != "descriptive"
            or old.get("difference_basis") != "left - right"
        ):
            raise ValueError("Cannot reuse an incomplete or incompatible comparison")
        keys = old["rows"][0]["keys"]
        if not isinstance(keys, dict) or not keys or not isinstance(old["where"], dict):
            raise ValueError("Invalid comparison keys or filters")
        for field in _FIELDS:
            if getattr(args, field) is None:
                value = ",".join(keys) if field == "keys" else old[field]
                if not isinstance(value, str):
                    raise ValueError(f"Invalid stored {field}")
                setattr(args, field, value)
        if not args.where:
            for col, term in old["where"].items():
                if not isinstance(term, str) or "=" in col:
                    raise ValueError("Invalid stored filter")
                args.where.append(f"{col}={term}")
        if args.unit_column is None:
            label = old["unit_column"]
            if not isinstance(label, str):
                raise ValueError("Invalid stored unit column")
            if not label.startswith("(declared"):
                args.unit_column = label
    missing = [f"--{k}" for k in _FIELDS if not getattr(args, k)]
    if missing:
        raise ValueError(
            "Supply " + ", ".join(missing) + " or --reuse with a prior review record"
        )


def _save(report, record, content, data):
    # Open exclusively. If a write fails, remove only files created by this call.
    created = []
    try:
        with ExitStack() as stack:
            for path, text in ((record, data), (report, content)):
                stream = stack.enter_context(path.open("x", encoding="utf-8"))
                created.append((path, os.fstat(stream.fileno())))
                stream.write(text)
    except Exception:
        for path, identity in created:
            try:
                if os.path.samestat(identity, path.lstat()):
                    path.unlink()
            except OSError:
                pass
        raise


def review(args):
    report = args.out
    record = report.with_suffix(".json")
    inferred = args.project is None
    if inferred:
        args.project = report.with_suffix(".evidence")
        if args.project.exists() or args.project.is_symlink():
            raise ValueError(
                "Evidence path already exists. Select a project explicitly."
            )
    if (
        report.suffix.lower() != ".html"
        or (
            not inferred
            and not report.parent.is_dir()
            and not report.parent.resolve().is_relative_to(args.project.resolve())
        )
        or any(p.exists() or p.is_symlink() for p in (report, record))
    ):
        raise ValueError(
            "Choose a new .html and .json pair inside --project or an existing directory"
        )
    _mapping(args)
    checked = None
    if getattr(args, "mesh_counts", False) and not args.cases:
        raise ValueError("--mesh-counts requires --cases")
    if args.cases:
        checked = preflight.collect([args.cases], scan=True)
        if checked["counts"].get("error") or not checked["cases"]:
            return 2, {
                "status": "preflight_failed",
                "preflight": checked,
                "solver_started": False,
            }
        roots = [Path(item["path"]).resolve() for item in checked["cases"]]
        if getattr(args, "mesh_counts", False):
            from .foam_counts import inventory

            checked["mesh_inventory"] = [inventory(root) for root in roots]
        for output in (report, record, args.project):
            if any(output.resolve().is_relative_to(root) for root in roots):
                raise ValueError(
                    "Keep reports and project outputs outside the input cases"
                )
    table = compare_table.compare(args)
    if table["status"] != "descriptive" or not table["rows"]:
        return 1, table
    payload = {
        "schema": "navifield.review/1",
        "comparison": table,
        "preflight": checked,
        "note": args.note,
        "solver_started": False,
        "html": str(report),
        "record": str(record),
    }
    rendered = review_html.render(table, checked, args.note)
    if not report.parent.is_dir():
        if not report.parent.resolve().is_relative_to(args.project.resolve()):
            raise ValueError("Keep new report directories inside --project")
        report.parent.mkdir(parents=True, exist_ok=True)
    _save(
        report,
        record,
        rendered,
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
    )
    if not getattr(args, "brief", False):
        return 0, payload
    rows = table["rows"]
    result = {
        "status": "descriptive",
        "project": str(args.project),
        "html": str(report),
        "record": str(record),
        "unit": table["difference_unit"],
        "max_abs": table["max_absolute_difference"],
        "max_keys": table["max_keys"][:12],
        "basis": table["difference_basis"],
        "matched": len(rows),
        "rows_omitted": max(0, len(rows) - 12),
        "unpaired": [len(table[x]) for x in ("left_only", "right_only")],
        "rows": [
            {k: row[k] for k in ("keys", "left", "right", "difference")}
            for row in rows[:12]
        ],
        "solver_started": False,
        "independence_verified": False,
    }
    if checked:
        result["preflight_counts"] = checked["counts"]
        if "mesh_inventory" in checked:
            result["mesh_inventory"] = checked["mesh_inventory"][:12]
            result["meshes_omitted"] = max(0, len(checked["mesh_inventory"]) - 12)
    return 0, result


def run(args):
    try:
        if args.action == "preflight":
            payload = preflight.collect(args.paths, scan=args.scan)
            code = 2 if payload["counts"].get("error") else 0
        else:
            code, payload = review(args)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        ArithmeticError,
        RuntimeError,
        csv.Error,
    ) as exc:
        code, payload = (
            2,
            {"status": "invalid", "message": str(exc), "solver_started": False},
        )
    print(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    )
    return code
