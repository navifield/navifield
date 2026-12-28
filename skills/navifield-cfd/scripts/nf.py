"""Dispatch only to explicitly installed local NaviField modules; no background service."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULES = {"open": "navifield.local_cli", "pro": "scripts.navifield_extensions"}
CORE = {
    "open": (
        "navifield/__init__.py",
        "navifield/local_cli.py",
        "navifield/compare_table.py",
        "navifield/preflight.py",
        "navifield/watch.py",
        "navifield/mesh_loop.py",
        "navifield/mesh_control.py",
        "navifield/mesh_astra.py",
        "navifield/mesh_history.py",
        "navifield/decision_digest.py",
        "navifield/live_monitor.py",
        "navifield/transient_check.py",
        "navifield/review.py",
        "navifield/review_html.py",
        "navifield/alternative_assessment.py",
        "navifield/evidence_tables.py",
    ),
    "pro": (
        "scripts/navifield_extensions.py",
        "scripts/_navifield_open.py",
        "backend/__init__.py",
    ),
}
BOOT = """import runpy,sys,importlib.util
from pathlib import Path
root, module,shared = sys.argv[1:4]
sys.path[:0] = [shared,root] if shared!=root else [root]
sys.argv = [module] + sys.argv[4:]
def verify(name, folder,expected):
    spec = importlib.util.find_spec(name)
    if not spec or not spec.origin or Path(spec.origin).resolve()!=Path(folder,expected):
        sys.exit("Unexpected module location for "+name)
verify("navifield",shared,"navifield/__init__.py")
if module=="scripts.navifield_extensions":
    verify("backend",root,"backend/__init__.py")
    runpy.run_path(str(Path(root,"scripts/navifield_extensions.py")),run_name="__main__")
else:
    verify(module,shared,"navifield/local_cli.py")
    runpy.run_module(module, run_name="__main__")
"""


def fingerprint(root, product):
    digest = hashlib.sha256()
    names = list(CORE[product])
    if product == "open":
        names.extend(
            sorted(
                f.relative_to(root).as_posix()
                for f in (root / "navifield").glob("foam_*.py")
            )
        )
        for pattern in (
            "mesh*.py",
            "watch*.py",
            "terminal_report*.py",
            "field_task.py",
            "resource*.py",
            "path_safety.py",
            "toolchains.py",
        ):
            names.extend(
                sorted(
                    path.relative_to(root).as_posix()
                    for path in (root / "navifield").glob(pattern)
                    if path.relative_to(root).as_posix() not in names
                )
            )
    for name in names:
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or redirected module {path}")
        digest.update(name.encode("utf8"))
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


_CHECK_MESH = """import sys, json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from navifield.mesh_binding import read_binding, verify_binding
try:
    data = read_binding(Path(sys.argv[2])) if len(sys.argv)>2 else verify_binding(json.load(sys.stdin))
except (OSError, ValueError, KeyError, TypeError) as exc:
    sys.exit('Astra: '+str(exc)[:270])
print(json.dumps(data, ensure_ascii=False))
"""


def check_binding(config, path=None):
    entry = config["open"]
    root = Path(entry["root"])
    if not root.is_absolute() or fingerprint(root, "open") != entry.get("core_sha256"):
        raise ValueError("Check the trusted Open installation before binding Astra.")
    cmd = [entry["python"], "-I", "-B", "-X", "utf8", "-c", _CHECK_MESH, str(root)]
    if path is not None:
        cmd.append(str(path))
    result = subprocess.run(
        cmd,
        capture_output=True,
        input=json.dumps(config.get("astra")),
        timeout=90,
        encoding="utf8",
        check=False,
    )
    if result.returncode:
        raise ValueError(
            result.stderr.strip()[-320:] or "Astra binding could not be verified"
        )
    return json.loads(result.stdout)


def native_args(config, args):
    # Never consult a project-local config, and never mix two tool installations.
    keys = ("astra_root", "astra_python", "astra_site", "tool_json", "revision")
    opts = {"--" + k.replace("_", "-"): k for k in keys}
    names = {a.partition("=")[0] for a in args}
    if args[:1] == ["mesh-block"] and not names.intersection(("-h", "--help")):
        if "--tool-json" in names or "astra" not in config:
            raise ValueError(
                "Use the installed Astra binding for mesh-block, or the local CLI for explicit configuration."
            )
        return list(args) + ["--tool-json", check_binding(config)["tool_json"]]
    if args[:1] != ["mesh-loop"] or "--step" not in names or "astra" not in config:
        return args
    if names.intersection(opts) or names.intersection(("-h", "--help")):
        return args
    checked = check_binding(config)
    return list(args) + [
        arg
        for flag, key in opts.items()
        if checked.get(key)
        for arg in (flag, checked[key])
    ]


def local_command(config, product, args):
    entry = config.get(product)
    if not entry:
        raise ValueError(f"{product} is not configured for this skill")
    python, root = Path(entry["python"]), Path(entry["root"])
    module = MODULES[product]
    if not root.is_absolute() or not python.is_absolute() or not python.is_file():
        raise ValueError(
            f"{product} needs a valid local Python and absolute package root"
        )
    if fingerprint(root, product) != entry.get("core_sha256"):
        raise ValueError(
            f"{product} changed. Verify the build and rebind its root with --update."
        )
    shared = Path(config["open"]["root"])
    if product == "pro" and (
        not shared.is_absolute()
        or fingerprint(shared, "open") != config["open"]["core_sha256"]
    ):
        raise ValueError(
            "Check the Open installation before inspecting enterprise extensions."
        )
    # Ignore PYTHONPATH and the case directory, retaining installed user-site dependencies.
    return [
        str(python),
        "-E",
        "-P",
        "-B",
        "-X",
        "utf8",
        "-c",
        BOOT,
        str(root),
        module,
        str(shared),
        *native_args(config, args),
    ]


def health(config, product):
    args = ["review", "--help"] if product == "open" else ["--json"]
    try:
        cmd = local_command(config, product, args)
        h = subprocess.run(
            cmd,
            capture_output=True,
            check=False,
            timeout=20,
            encoding="utf8",
            errors="replace",
        )
        if h.returncode:
            raise ValueError((h.stderr or h.stdout).strip()[-250:])
        if product == "pro":
            info = json.loads(h.stdout)
            if (
                not isinstance(info, dict)
                or info.get("schema") != "navifield.pro.extensions/1"
                or info.get("solver_started") is not False
                or info.get("inference_started") is not False
            ):
                raise ValueError("Unexpected enterprise catalogue response")
        actions = (
            [
                "review",
                "compare-table",
                "preflight",
                "mesh-loop",
                "mesh-block",
                "watch-run",
                "verify-report",
                "decision-digest",
                "watch",
                "wait",
                "lookup",
                "evidence show",
                "continue show",
            ]
            if product == "open"
            else ["pro-extensions"]
        )
        return {
            "available": True,
            **(
                {
                    "astra_revision": config["astra"]["revision"],
                    "astra_verification": "on_step",
                }
                if product == "open" and config.get("astra")
                else {}
            ),
            "actions": actions,
            "checked": args,
            "revision": config[product].get("revision"),
            "revision_source": "installer label",
            "core_sha256": config[product]["core_sha256"],
        }
    except (OSError, KeyError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "reason": str(exc)}


def lookup(config, argv):
    p = argparse.ArgumentParser(
        description="Search the local catalogue. Review returned candidates before use."
    )
    p.add_argument("--text", required=True)
    p.add_argument(
        "--search",
        action="append",
        required=True,
        help="quantity=TERM or method=TERM etc.",
    )
    a = p.parse_args(argv)
    cmd = ["assess", "alternative", "--text", a.text]
    for entry in a.search:
        cmd.extend(["--search", entry])
    child = subprocess.run(
        local_command(config, "open", cmd),
        capture_output=True,
        check=False,
        encoding="utf8",
    )
    if child.returncode:
        raise ValueError((child.stdout or child.stderr)[-450:])
    searches = json.loads(child.stdout)["searches"]
    matches = []
    for item in searches[1:]:
        result = item["result"]
        entries = (
            result
            if isinstance(result, list)
            else result.get("features", result.get("candidates", []))
        )
        fields = (
            "solver",
            "version",
            "id",
            "name",
            "status",
            "target",
            "source",
            "doi",
            "title",
            "software",
        )
        matches.append(
            {
                "term": item["term"],
                "kind": item["kind"],
                "returned": len(entries),
                "examples": [
                    {k: v for k, v in row.items() if k in fields} for row in entries[:8]
                ],
            }
        )
    emit(
        {
            "initial": searches[0]["result"].get("coverage"),
            "matches": matches,
            "scope": "catalogue only; engineering applicability unverified",
            "solver_started": False,
        }
    )
    return 0


def main(args):
    if not args or args[0] in ("-h", "--help"):
        print(
            "nf.py status | review | compare-table | preflight | mesh-loop | mesh-block | watch-run | verify-report | decision-digest | watch | wait | lookup | evidence show | continue show | pro-extensions. Use --help after each action."
        )
        return 0
    try:
        config = json.loads((HERE / "local.json").read_bytes())
        if (
            not isinstance(config, dict)
            or config.get("managed_by") != "navifield-cfd/1"
        ):
            raise ValueError("Invalid local binding")
        if args[0] == "status":
            result = {p: health(config, p) for p in MODULES}
            if args[1:] == ["--brief"]:
                emit(
                    {
                        k: (v.get("actions") if v["available"] else False)
                        for k, v in result.items()
                    }
                )
            else:
                emit(result)
            return 0 if result["open"]["available"] else 2
        if args[0] == "lookup":
            return lookup(config, args[1:])
        if args[0] == "wait":
            # Only the read-only subset of the retained-run command belongs to this skill.
            p = argparse.ArgumentParser(
                description="Wait once for an existing Open run"
            )
            p.add_argument("--project", required=True)
            p.add_argument("--rid", required=True)
            p.add_argument("--timeout", type=float, default=3600)
            a = p.parse_args(args[1:])
            if not 0 < a.timeout < float("inf"):
                raise ValueError("Set a finite positive timeout")
            cmd = local_command(
                config,
                "open",
                [
                    "wait",
                    "--project",
                    a.project,
                    "--rid",
                    a.rid,
                    "--timeout",
                    str(a.timeout),
                ],
            )
        elif args[0] == "pro-extensions":
            cmd = local_command(config, "pro", args[1:] or ["--json"])
        elif args[0] in (
            "preflight",
            "compare-table",
            "review",
            "watch",
            "mesh-loop",
            "mesh-block",
            "watch-run",
            "verify-report",
            "decision-digest",
        ) or args[:2] in (
            ["evidence", "show"],
            ["continue", "show"],
        ):
            cmd = local_command(config, "open", args)
        else:
            raise ValueError("Unknown operation. Use --help for local review commands.")
        return subprocess.call(cmd)
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        emit({"status": "unavailable", "message": str(exc), "solver_started": False})
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
