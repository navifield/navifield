"""Continue an existing local project using installed read-only evidence tools."""
import json
from pathlib import Path



def register(sub):
    parser = sub.add_parser("continue", help="Reopen research progress by target across existing runs")
    actions = parser.add_subparsers(dest="continuation_action", required=True)
    for name in ("show", "bind", "init"):
        action = actions.add_parser(name, help="Inspect current progress" if name == "show" else
                                    "Associate requirement targets with explicit evidence records" if name == "bind" else
                                    "Initialize or open an existing project identity without starting a run")
        action.add_argument("--project", type=Path, required=True)
        action.add_argument("--json", action="store_true", help="Print the complete machine-readable ledger")
        if name == "bind":
            action.add_argument("--spec", type=Path, required=True, help="Project and target association JSON")


def _render(result):
    lines = [result["original_request"], f"Project {result['project_id']} · revision {result['revision']}"]
    for row in result["targets"]:
        lines.append(f"\n{row['id']} · {row.get('definition') or row.get('quantity') or ''} · {row['status']}")
        if row.get("run_id"):
            lines.append(f"  {row['run_id']} / {row['evidence_id']}")
        for source in row["sources"]:
            lines.append("  " + source["path"])
        if row.get("location"):
            lines.append("  " + json.dumps(row["location"], ensure_ascii=False))
        if row.get("metrics"):
            lines.append("  " + json.dumps(row["metrics"], ensure_ascii=False))
        if row.get("scope"):
            lines.append("  " + row["scope"])
        if row.get("assessment"):
            assessment = row["assessment"]
            lines.append(f"  Assessment: {assessment['path']} / {assessment['status']}")
            lines.extend("  " + issue for issue in assessment["issues"])
            if assessment["next_action"] and not row.get("run_id"):
                lines.append("  " + json.dumps(assessment["next_action"], ensure_ascii=False))
        lines.extend("  " + text for text in row["missing"])
        lines.append("  " + row["next_action"])
        lines.append(f"  Checked source reusable: {row['source_reusable']}")
    lines.append("\nExecution requires fresh confirmation of a specific plan.")
    return "\n".join(lines)


def run(args):
    from . import continuation
    from .run_evidence_sources import read_object
    try:
        if args.continuation_action == "init":
            from .project import open_project
            from .execution_common import _case_writer
            with _case_writer(args.project.resolve(), args.project.resolve()):
                metadata = open_project(args.project)
            print(json.dumps({"project_id": metadata["project_id"], "execution_authorized": False,
                              "solver_started": False}))
            return 0
        if args.continuation_action == "bind":
            result = continuation.bind(args.project, read_object(args.spec))
        else:
            result = continuation.show(args.project)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False) if args.json else _render(result))
        return 0
    except (ValueError, OSError, TypeError, KeyError, AttributeError) as error:
        print(json.dumps({"status": "invalid", "message": str(error), "execution_authorized": False},
                         ensure_ascii=False))
        return 2
