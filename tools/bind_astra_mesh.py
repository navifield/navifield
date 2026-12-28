"""Record an explicitly trusted, local Astra installation. Never launch Astra."""

import argparse
import importlib.util
import json
import stat
import sys
from pathlib import Path


def _load_open(root):
    if not sys.flags.isolated:
        raise ValueError("Run the binding tool with python -I -B")
    source = Path(__file__).resolve().parents[1]
    if root is None:
        if (source / "pyproject.toml").is_file() and (
            source / "navifield/mesh_binding.py"
        ).is_file():
            root = source
        else:
            spec = importlib.util.find_spec("navifield")
            if spec is None or not spec.origin:
                raise ValueError(
                    "Supply --open-root or use the interpreter with Open installed"
                )
            root = Path(spec.origin).parents[1]
    if (
        not root.is_absolute()
        or ".." in root.parts
        or root.drive.startswith(("//", "\\\\"))
        or str(root).startswith("//")
    ):
        raise ValueError("Use an absolute local --open-root")
    if sys.platform == "win32":
        from ctypes import windll

        if windll.kernel32.GetDriveTypeW(root.anchor) == 4:
            raise ValueError("Use an Open installation on a local drive")
    package = root / "navifield"
    for item in [
        *reversed(package.parents),
        package,
        *(
            package / name
            for name in (
                "__init__.py",
                "mesh_binding.py",
                "mesh_astra.py",
                "mesh_history.py",
            )
        ),
    ]:
        info = item.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Redirected Open path: {item}")
    sys.path.insert(0, str(root))
    from navifield import mesh_binding

    if Path(mesh_binding.__file__).resolve() != package / "mesh_binding.py":
        raise ValueError("Unexpected Open installation")
    mesh_binding.direct(root)
    return mesh_binding


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--trust-local",
        action="store_true",
        required=True,
        help="Confirm these specific machine paths have already been reviewed",
    )
    parser.add_argument(
        "--open-root", type=Path, help="Optional absolute trusted Open package parent"
    )
    parser.add_argument("--astra-root", type=Path, required=True)
    parser.add_argument("--astra-python", type=Path, required=True)
    parser.add_argument("--astra-site", type=Path)
    parser.add_argument("--tool-json", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New absolute JSON path outside the project",
    )
    args = parser.parse_args(argv)
    try:
        api = _load_open(args.open_root)
        output = api.direct(args.output)
        if output.suffix.lower() != ".json" or not output.parent.is_dir():
            raise ValueError(
                "Supply a new JSON path inside an existing trusted directory"
            )
        binding = api.make_binding(
            astra_root=args.astra_root,
            astra_python=args.astra_python,
            astra_site=args.astra_site,
            tool_json=args.tool_json,
            revision=args.revision,
        )
        if any(
            output.is_relative_to(Path(binding[k]))
            for k in ("astra_root", "astra_site")
            if binding[k]
        ):
            raise ValueError("Keep the binding outside the Astra snapshot and packages")
        raw = json.dumps(binding, ensure_ascii=False, indent=2).encode("utf8")
        if len(raw) > api.LIMIT:
            raise ValueError("Binding exceeds 64 KiB")
        with output.open("xb") as stream:
            stream.write(raw)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            {
                "status": "recorded",
                "path": str(output),
                "revision": binding["revision"],
                "native_run": False,
                "solver_started": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
