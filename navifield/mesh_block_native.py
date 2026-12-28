"""Windows OpenFOAM v2606 mesh-only deck and owned, time-bounded processes."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from .foam_case import require
from .mesh_astra import _file, _hash
from .mesh_block_audit import mesh_files
from .mesh_block_dict import render
from .mesh_history import local, save
from .resource_limits import ResourceOwner
from .toolchains import build_environment, resolve_tool

# Same reviewed Windows build as the native Astra tool register.
BINS = {
    "blockMesh": "fc440680bd289e37b2934b0d04c16fe13201166ccef05e239f8cd73ae856ec9d",
    "checkMesh": "fffeee89f32abbb6c5f81207004003d0fdb95485e501bccf3d2c19dff691b30e",
}
JOBS = (
    ("blockMesh", "blockMesh", ()),
    ("standard", "checkMesh", ()),
    ("extended", "checkMesh", ("-allTopology", "-allGeometry")),
)
ENV_KEYS = {
    "SYSTEMROOT",
    "WINDIR",
    "WM_PROJECT",
    "WM_PROJECT_VERSION",
    "WM_PROJECT_DIR",
    "FOAM_ETC",
    "WM_OPTIONS",
    "FOAM_SIGFPE",
    "FOAM_LIBBIN",
    "FOAM_APPBIN",
    "PATH",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
}
RESOURCE = {"cores": 1, "memory_bytes": 4 * 1024**3}
TOOL_SECONDS = 90


def tools(path):
    require(os.name == "nt", "此工具只支持本机 Windows 的已核验 OpenFOAM v2606")
    entry = json.loads(_file(local(path), 2 * 1024**2).decode("utf-8-sig"))
    require(
        isinstance(entry, dict)
        and not set(entry) - {"roots", "environment", "hashes"}
        and isinstance(entry.get("environment"), dict)
        and set(entry["environment"]) <= ENV_KEYS,
        "拒绝环境脚本或额外的工具配置",
    )
    env = entry["environment"]
    require(
        env["WM_PROJECT"] == "OpenFOAM" and env["WM_PROJECT_VERSION"] == "v2606",
        "需要 v2606",
    )
    exe = {}
    for name, pin in BINS.items():
        program, _ = resolve_tool({"foam": entry}, "foam", name)
        require(_hash(local(program)) == pin, "原生程序摘要与核验版本不符 " + name)
        exe[name] = str(program)
    # The installation may have an ASCII alias to an archive drive. Resolve and
    # compare its real target but keep OpenFOAM's original ASCII environment.
    root = Path(exe["blockMesh"]).parent
    require(root == Path(exe["checkMesh"]).parent, "两个程序不在同一目录")
    base = root.parents[2]
    windows = Path(os.environ["SystemRoot"])

    def same(value, expected):
        require(
            Path(value).is_absolute()
            and not str(value).startswith(("//", "\\\\"))
            and Path(value).samefile(expected),
            "工具环境路径与已确认部署不符",
        )

    for key, target in (
        ("FOAM_APPBIN", root),
        ("FOAM_LIBBIN", root),
        ("WM_PROJECT_DIR", base),
        ("FOAM_ETC", base / "etc"),
        ("SYSTEMROOT", windows),
        ("WINDIR", windows),
    ):
        same(env[key], target)
    # This serial route does not need the optional MPI search path.
    env["PATH"] = env["FOAM_APPBIN"] + ";" + str(windows / "System32")
    return {
        "programs": exe,
        "hashes": BINS,
        "etc_sha256": _hash(local(base / "etc/controlDict")),
        "tool_sha256": _hash(path),
    }, build_environment(
        entry,
        base={},
        threads={
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        },
    )


def _dictionary(name, body):
    return (
        "FoamFile\n{\nversion 2.0; format ascii; class dictionary; object "
        + name
        + ";\n}\n"
        + body
        + "\n"
    ).encode("ascii")


def deck(block, grading):
    return {
        "blockMeshDict": render(block, grading),
        "controlDict": _dictionary(
            "controlDict",
            "application blockMesh; startFrom startTime; startTime 0; stopAt endTime; endTime 0; deltaT 1; writeControl timeStep; writeInterval 1; writeFormat ascii; writePrecision 15; writeCompression off; runTimeModifiable false;",
        ),
        "fvSchemes": _dictionary(
            "fvSchemes",
            "ddtSchemes { default steadyState; } gradSchemes { default Gauss linear; } divSchemes { default none; } laplacianSchemes { default Gauss linear corrected; } interpolationSchemes { default linear; } snGradSchemes { default corrected; }",
        ),
        "fvSolution": _dictionary("fvSolution", "solvers {}"),
    }


def _launch(folder, stage, command, env, deadline):
    task = local(folder / stage)
    task.mkdir()
    owner = ResourceOwner(RESOURCE, task)
    process = None
    record = {
        "argv": command,
        "started": time.time(),
        "job_name": owner.name,
        "status": "failed",
    }
    try:
        options = owner.spawn_options()
        options["creationflags"] |= subprocess.CREATE_NO_WINDOW
        scratch = str(owner.scratch)
        private = {
            **env,
            "TEMP": scratch,
            "TMP": scratch,
            "HOME": scratch,
            "USERPROFILE": scratch,
        }
        with local(folder / (stage + ".log")).open("xb") as output:
            if time.monotonic() >= deadline:
                raise TimeoutError("总墙钟预算耗尽")
            process = subprocess.Popen(
                command,
                cwd=folder / "case",
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                env=private,
                shell=False,
                **options,
            )
            record["pid"] = process.pid
            owner.attach_and_resume(process)
            try:
                code = process.wait(
                    timeout=max(0, min(TOOL_SECONDS, deadline - time.monotonic()))
                )
            except subprocess.TimeoutExpired as exc:
                record["status"] = "timed_out"
                raise TimeoutError(stage + " 超时") from exc
            record["exit_code"] = code
            require(code == 0, f"{stage} 退出码 {code}")
    finally:
        try:
            if process is not None:
                try:
                    owner.terminate(process)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=5)
                owner.wait_empty(process)
                record["resources"] = owner.observation()
                record["empty"] = True
                if record.get("exit_code") == 0:
                    record["status"] = "complete"
        finally:
            owner.close()
            record["ended"] = time.time()
            save(local(task / "owner.json"), record)


def generate(folder, plan, block, grading, deadline):
    case = local(folder / "case")
    (case / "system").mkdir(parents=True)
    (case / "constant").mkdir()
    generated = deck(block, grading)
    for name, data in generated.items():
        with (case / "system" / name).open("xb") as out:
            out.write(data)
    mesh = None
    for stage, name, options in JOBS:
        pins, env = tools(Path(plan["tool_json"]))
        require(pins == plan["tools"], "本机工具配置已变化")
        require(
            all(
                _file(local(case / "system" / key), 2**20) == value
                for key, value in generated.items()
            ),
            "隔离字典发生变动",
        )
        program = pins["programs"][name]
        command = [program, "-case", case.as_posix(), *options]
        _launch(folder, stage, command, env, deadline)
        after = mesh_files(case)
        require(mesh is None or after == mesh, "复检期间网格内容变化")
        mesh = after
    return mesh
