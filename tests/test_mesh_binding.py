"""Trust-boundary tests with inert files only. No native tool is started."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from navifield import mesh_astra, mesh_binding

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "bind_astra_mesh.py"
SHA = "3" * 40


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(root):
    files = {
        p.relative_to(root).as_posix(): digest(p)
        for p in (root / "backend").rglob("*")
        if p.is_file()
    }
    (root / "code.json").write_text(
        json.dumps({"revision": SHA, "files": files}), encoding="utf8"
    )


@pytest.fixture
def paths(tmp_path):
    root = tmp_path / "本机快照"
    api = root / mesh_astra.MESH_API
    api.parent.mkdir(parents=True)
    api.write_text("raise RuntimeError('Astra imported')", encoding="utf8")
    bin_path = tmp_path / "bin"
    bin_path.mkdir()
    hashes = {}
    for name in mesh_binding.PROGRAMS:
        file = bin_path / (name + ".exe")
        file.write_text("inert " + name, encoding="utf8")
        hashes[name] = digest(file)
    (root / mesh_binding.PROJECT).write_text(
        f"raise AssertionError('imported')\nBINS = {hashes!r}\n", encoding="utf8"
    )
    manifest(root)
    interpreter = tmp_path / "python.exe"
    interpreter.write_text("inert interpreter", encoding="utf8")
    tool = tmp_path / "tool.json"
    tool.write_text(json.dumps({"roots": [str(bin_path)]}), encoding="utf8")
    return {
        "astra_root": root,
        "tool_json": tool,
        "astra_python": interpreter,
        "revision": SHA,
    }


def call(output, config, *extra, script=SCRIPT, trust=True, code=0):
    args = [sys.executable, "-I", "-B", str(script), "--output", str(output)]
    if trust:
        args.append("--trust-local")
    for name, value in config.items():
        args += ["--" + name.replace("_", "-"), str(value)]
    result = subprocess.run(
        [*args, *map(str, extra)],
        cwd=output.parent,
        capture_output=True,
        check=False,
        timeout=20,
        env={**os.environ, "PYTHONPATH": str(output.parent)},
    )
    assert result.returncode == code, result.stderr
    if code == 0:
        info = json.loads(result.stdout)
        assert (
            info["status"] == "recorded"
            and not info["native_run"]
            and not info["solver_started"]
        )
        return mesh_binding.read_binding(output)
    return None


def test_source_script_preserves_native_preview_and_cannot_authorize(paths, tmp_path):
    output = tmp_path / "安装配置.json"
    fake = tmp_path / "navifield"
    fake.mkdir()
    (fake / "__init__.py").write_text(
        "raise AssertionError('project import')", encoding="utf8"
    )
    data = call(output, paths)
    assert data["schema"] == "navifield.astra-mesh/1" and data["astra_site"] is None
    assert mesh_binding.verify_binding(data) == data
    assert set(data["binaries"]) == set(mesh_binding.PROGRAMS)
    step = tmp_path / "test.step"
    step.write_bytes(b"ISO-10303-21; SI_UNIT(.MILLI.,.METRE.); END-ISO-10303-21;")
    spec = {
        "step": step,
        "project": tmp_path / "study",
        "mode": "auto",
        "divisions": [30],
        "max_rounds": 1,
        "wall_seconds": 100,
        "max_cells": 10000,
    }
    manual = mesh_astra.prepare({**spec, **paths})
    bound = mesh_astra.prepare(
        {**spec, **{k: data[k] for k in (*mesh_binding.PATHS, "revision")}}
    )
    assert manual == bound and mesh_astra.approval(manual) == mesh_astra.approval(bound)
    assert set(spec).isdisjoint(data)
    assert not spec["project"].exists()
    original = output.read_bytes()
    call(output, paths, code=2)
    assert output.read_bytes() == original


def test_skill_binding_preview_and_recheck(tmp_path, paths):
    output = tmp_path / "trusted.json"
    call(output, paths)
    p = tmp_path / "test.step"
    p.write_bytes(b"ISO-10303-21; SI_UNIT(.MILLI.,.METRE.); END-ISO-10303-21;")
    dest = tmp_path / "skills"
    install = SCRIPT.with_name("install_codex_review.py")
    root = SCRIPT.parents[1]
    exe = [sys.executable, "-I", "-B", "-X", "utf8"]

    def run(*args, code=0):
        result = subprocess.run(
            [*exe, *map(str, args)],
            cwd=tmp_path,
            capture_output=True,
            encoding="utf8",
            timeout=40,
            check=False,
        )
        assert result.returncode == code, result.stderr + result.stdout
        return json.loads(result.stdout)

    bound = run(
        install, "--open-root", root, "--skills-dir", dest, "--astra-binding", output
    )
    assert bound["checks"]["open"]["astra_revision"] == SHA
    cli = dest / "navifield-cfd/scripts/nf.py"
    args = [cli, "mesh-loop", "--step", p, "--project", tmp_path / "out"]
    automatic = run(*args)
    manual = run(
        *args,
        "--astra-root",
        paths["astra_root"],
        "--astra-python",
        paths["astra_python"],
        "--tool-json",
        paths["tool_json"],
        "--revision",
        SHA,
    )
    assert automatic == manual and not automatic["native_run"]
    assert not (tmp_path / "out").exists()
    (tmp_path / "bin/checkMesh.exe").write_bytes(b"changed")
    assert run(*args, code=2)["status"] == "unavailable"
    # A changed native tool must not prevent offline replay of an existing record.
    history = tmp_path / "all-mesh.json"
    record = {
        "sample": "A",
        "revision": SHA,
        "state": "blocked",
        "phase_match": False,
        "original_admission": False,
    }
    history.write_text(json.dumps([record]), encoding="utf8")
    replay = run(cli, "mesh-loop", "--replay", history, "--project", tmp_path / "review")
    assert replay["native_run"] is False
    assert replay["status"] == "replayed" and replay["blocked"] == 1
    unbound = run(install, "--skills-dir", dest, "--update", "--without-astra")
    assert "astra_revision" not in unbound["checks"]["open"]
    assert run(*args, code=2)["status"] == "invalid"


def test_share_script_explicit_root_and_site(tmp_path, paths):
    script = tmp_path / "share" / "navifield" / "tools" / "bind_astra_mesh.py"
    script.parent.mkdir(parents=True)
    script.write_bytes(SCRIPT.read_bytes())
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "poison.pth").write_text("import poison", encoding="utf8")
    data = call(
        tmp_path / "local.json",
        paths,
        "--open-root",
        ROOT,
        "--astra-site",
        site,
        script=script,
    )
    assert data["astra_site"] == str(site)


def test_declines_implicit_trust_and_unmanaged_outputs(tmp_path, paths):
    output = tmp_path / "must-not-exist.json"
    call(output, paths, trust=False, code=2)
    call(output, paths, "--open-root", ".", code=2)
    call(output, paths, "--execute", code=2)
    call(paths["astra_root"] / "inside.json", paths, code=2)
    call(output.with_suffix(".py"), paths, code=2)
    assert not output.exists() and not output.with_suffix(".py").exists()


@pytest.mark.parametrize(
    "file",
    [
        "astra_python",
        "tool_json",
        "code.json",
        mesh_astra.MESH_API,
        *mesh_binding.PROGRAMS,
    ],
)
def test_modified_installation_rejected(tmp_path, paths, file):
    data = mesh_binding.make_binding(**paths)
    if file in mesh_binding.PROGRAMS:
        path = tmp_path / "bin" / (file + ".exe")
    else:
        path = paths.get(file, paths["astra_root"] / file)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        mesh_binding.verify_binding(data)


def test_binding_can_only_contain_fixed_fields_and_pins(tmp_path, paths):
    data = mesh_binding.make_binding(**paths)
    for wrong in (
        {"approve": "a" * 64},
        {"execute": True},
        {"project": str(tmp_path)},
        {"astra_root": "."},
        {"astra_site": "site-packages"},
        {"astra_python": "python.exe"},
        {"schema": None},
        {"tool_json": str(tmp_path / "other" / ".." / "tool.json")},
        {"revision": "a" * 40},
        {"binaries": {**data["binaries"], "checkMesh": "0" * 64}},
        {"manifest_sha256": "0" * 64},
    ):
        with pytest.raises(ValueError):
            mesh_binding.verify_binding({**data, **wrong})
    output = tmp_path / "bad.json"
    output.write_text('{"schema":"ignored",' + json.dumps(data)[1:], encoding="utf8")
    with pytest.raises(ValueError, match="重复"):
        mesh_binding.read_binding(output)
    with pytest.raises(ValueError):
        mesh_binding.read_binding(Path("local.json"))


def test_binary_mismatch_at_registration_even_with_rewritten_manifest(tmp_path, paths):
    (tmp_path / "bin" / "checkMesh.exe").write_bytes(b"unapproved build")
    with pytest.raises(ValueError, match="BINS"):
        mesh_binding.make_binding(**paths)


def test_dynamic_binary_table_not_evaluated(tmp_path, paths):
    root = paths["astra_root"]
    (root / mesh_binding.PROJECT).write_text("BINS = build()", encoding="utf8")
    manifest(root)
    with pytest.raises(ValueError, match="BINS"):
        mesh_binding.make_binding(**paths)
