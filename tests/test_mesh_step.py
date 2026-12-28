"""Entirely offline STEP contracts. The only process fixture refuses its synthetic request."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from test_mesh_binding import manifest
from test_mesh_binding import paths as paths  # noqa: PLC0414 - pytest fixture
from test_mesh_loop import FakeMesh, invoke

from navifield import (
    mesh_astra,
    mesh_binding,
    mesh_control,
    mesh_loop,
    mesh_step,
    mesh_step_evidence,
    terminal_report,
)


class Evidence(FakeMesh):
    """Emit a small fake Astra API record, including hashed log pairs and topology."""

    def execute(self, root, revision, source, req, tool, notify, stop):
        rec = super().execute(root, revision, source, req, tool, notify, stop)
        rid = "m" + rec["id"].zfill(12)
        del self.recs[rec["id"]]
        rec["id"] = rid
        self.recs[rid] = rec
        folder = root / "meshes" / rid
        opt = rec["optimized"]
        rec["jobs"][-1]["status"] = "complete"
        opt["patches"] = {"face": {}}
        opt["coverage"].update(
            relative_area_error={"face": 0.002},
            center_error={"face": 0},
            bounds_error={"face": 0.01},
            relative_volume_error=0.0002,
        )
        rec["geometry"] = {
            "method": "layered",
            "faces": {"face": {}},
            "polish": {"steps": [{}], "moved": 6, "before": [2], "after": [0]},
        }
        if "parent" in req:
            rec["raw"] = self.recs[req["parent"]]["optimized"]
            rec["stages"] = [
                stage for stage in rec["stages"] if stage["phase"] == "optimized"
            ]
            for key in ("faces", "owner", "neighbour", "boundary"):
                rec["outputs"][mesh_control._POLY + key] = req["files"][key]
            rec["polish"] = {"steps": [{}, {}], "moved": 2}
        for stage in rec["stages"]:
            phase = stage["phase"]
            extended = "extended" in stage["log_sha"]
            filename = phase + (
                "/checkMesh-extended.log" if extended else "/checkMesh.log"
            )
            log = folder / "data" / filename
            stage["process"] = {
                "sha256": "native",
                "argv": ["checkMesh", "-case", log.parent.as_posix()]
                + (["-allTopology", "-allGeometry"] if extended else []),
            }
            log.parent.mkdir(parents=True, exist_ok=True)
            verdict = (
                "Failed 1 mesh checks."
                if extended and not rec[phase]["extended_ok"]
                else "Mesh OK."
            )
            log.write_text(
                f"Mesh stats\n    cells: 50\n {verdict}\nEnd\n", encoding="utf8"
            )
            rec["outputs"][filename] = stage["log_sha"] = mesh_astra._hash(log)
        script = root.parent / "backend/diagnostic_viewer/general_step.py"
        rec["stages"].insert(
            0,
            {
                "app": "Gmsh",
                "phase": "data",
                "outcome": rec["stages"][0]["outcome"],
                "process": {
                    "sha256": "py",
                    "argv": ["python", "-I", "-B", str(script)],
                },
            },
        )
        (folder / "audit.json").write_text(json.dumps(rec), encoding="utf8")
        return rec


@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh_step, "pinned", lambda data: data)
    return {
        "mode": "layered",
        "step_batch": "optimize",
        "max_rounds": 2,
        "max_cells": 50,
        "wall_seconds": 20,
        "ports_sha256": None,
        "step": "fluid.step",
        "cad_sha256": "cad",
        "revision": "abc",
        "binaries": {"checkMesh": "native"},
        "astra_python_sha256": "py",
        "astra_root": str(tmp_path),
        "manifest_sha256": "m",
        "tool_sha256": "t",
        "divisions": [23],
        "project": str(tmp_path),
    }


def drive(plan, mesh, count=0):
    return mesh_step.drive_batch(
        mesh,
        {},
        plan,
        Path(plan["project"]),
        count,
        time.monotonic() + plan["wall_seconds"],
    )


@pytest.mark.parametrize(
    "verdicts,kwargs,status",
    [
        (["ok"], {}, "passed"),
        (["rejected", "ok"], {}, "passed"),
        (
            ["rejected", "rejected", "ok"],
            {"divisions": [23, 28], "max_rounds": 3},
            "passed",
        ),
        (["rejected", "duplicate"], {}, "stalled"),
        (["rejected"], {"max_rounds": 1}, "budget_exhausted"),
        (["rejected", "rejected"], {}, "budget_exhausted"),
        (["ok"], {"max_cells": 49}, "budget_exhausted"),
        ([], {"wall_seconds": 0}, "budget_exhausted"),
        (["failed"], {}, "failed"),
        (["missing"], {}, "failed"),
    ],
)
def test_automatic(plan, verdicts, kwargs, status):
    result = drive({**plan, **kwargs}, Evidence(verdicts))
    assert result["status"] == status and result["rounds"] == len(verdicts)
    assert result["schema"] == "navifield.step-mesh/1" and not result["solver_started"]
    if status == "passed":
        a = result["attempts"]
        assert result["extended_ok"] and result["standard_ok"]
        assert a[0]["internal_repair"]["moved_in_memory"] == 6
        assert a[0]["action"] == "generate"
        if len(a) > 1:
            assert (
                a[1]["action"] == "repair_local" and a[1]["parent_mesh"] == a[0]["id"]
            )
            assert (
                a[1]["changed_points"] == 1
                and a[1]["internal_repair"]["moved_in_memory"] == 2
            )
            assert a[0]["failed_checks"] and not a[0]["quality"]["extended_ok"]
            assert a[0]["defects"]["bad"] == 2
        assert all(Path(v).is_file() for v in result["evidence"].values())


@pytest.mark.parametrize("tamper", ["log", "summary", None])
def test_once_rechecks_parent(plan, tamper):
    mesh = Evidence(["rejected", "ok"])
    plan["step_batch"] = "once"
    result = drive(plan, mesh)
    assert result["status"] == "continue" and len(mesh.recs) == 1
    assert result["next_operation"]["action"] == "repair_local"
    if tamper:
        key = "standard_log" if tamper == "log" else "round_file"
        Path(result["evidence"][key]).write_text("{}", encoding="utf8")
    done = drive(plan, mesh, 1)
    assert done["status"] == ("failed" if tamper else "passed")
    assert len(mesh.recs) == (1 if tamper else 2)


@pytest.mark.skipif(os.name != "nt", reason="Windows execution guard")
def test_once_deadline_and_no_restart(plan, monkeypatch):
    mesh = Evidence(["rejected"])
    plan["step_batch"] = "once"
    plan["astra_root"] = str(Path(plan["project"]) / "mesh-step")
    digest = mesh_astra.approval(plan)

    def stub(task, plan, packet):
        return mesh_step.drive_batch(
            mesh, {}, plan, task.parent, packet["count"], packet["deadline"]
        )

    monkeypatch.setattr(mesh_step, "_owned", stub)
    first = mesh_step.launch(plan, digest, None)
    assert first["status"] == "continue"
    folder = Path(first["details"])
    with pytest.raises(FileExistsError):
        mesh_step.launch(plan, digest, None)
    with pytest.raises(ValueError):
        mesh_step.launch(plan, digest, "elsewhere")
    clock = time.monotonic()
    monkeypatch.setattr(mesh_step.time, "monotonic", lambda: clock + 30)
    expired = mesh_step.launch(plan, digest, folder)
    assert expired["status"] == "budget_exhausted" and len(mesh.recs) == 1
    with pytest.raises(ValueError):
        mesh_step.launch(plan, digest, folder)


def test_ports(tmp_path, monkeypatch):
    step = tmp_path / "single.step"
    path = step.with_suffix(".ports.json")
    path.write_text(
        json.dumps({"ports": [{"label": "a", "area_mm2": 4, "center_mm": [1, 2, 3]}]}),
        encoding="utf8",
    )
    face = {"candidate": "a", "area": 4, "center": [1, 2, 3]}
    opt = {
        "patches": {"patch": {}},
        "coverage": {
            "relative_area_error": {"patch": 0.01},
            "center_error": {"patch": 0.0},
            "bounds_error": {"patch": 0.002},
            "relative_volume_error": 0,
            "passed": True,
        },
    }
    record = {
        "raw": opt,
        "optimized": opt,
        "geometry": {"faces": {"patch": face}, "bounds_mm": [0, 0, 0, 5, 5, 5]},
    }
    plan = {"step": str(step), "ports_sha256": mesh_astra._hash(path)}
    normals = iter([1, 1, 1, -1])
    monkeypatch.setattr(
        mesh_step_evidence, "_port_normals", lambda *_: {"a": [0, 0, next(normals)]}
    )
    assert mesh_step_evidence._surface_check(plan, record, tmp_path)["ports"] == {
        "a": "patch"
    }
    with pytest.raises(ValueError, match="方向"):
        mesh_step_evidence._surface_check(plan, record, tmp_path)
    face["area"] = 5
    with pytest.raises(ValueError, match="面积"):
        mesh_step_evidence._surface_check(plan, record, tmp_path)
    opt["coverage"]["relative_volume_error"] = 0.011
    with pytest.raises(ValueError, match="误差"):
        mesh_step_evidence._surface_check(plan, record, tmp_path)


def source(tmp_path, config):
    step = tmp_path / "in" / "fluid.step"
    step.parent.mkdir()
    step.write_bytes(b"ISO-10303-21; SI_UNIT(.MILLI.,.METRE.); END-ISO-10303-21;")
    return {
        "step": step,
        "project": tmp_path / "w",
        "binding": mesh_binding.make_binding(**config),
    }


def test_plan(tmp_path, paths, monkeypatch, capsys):
    config = source(tmp_path, paths)
    preview = mesh_loop.run_step(**config)
    assert preview["status"] == "preview", preview
    assert not config["project"].exists() and not preview["native_run"]
    assert preview["resources"] == {"cores": 2, "memory_bytes": 4 * 1024**3}
    digest = preview["approval_sha256"]
    args = [
        "--step",
        config["step"],
        "--project",
        config["project"],
        "--step-batch",
        "optimize",
    ]
    for k, v in paths.items():
        args.extend(["--" + k.replace("_", "-"), v])
    assert invoke(capsys, args) == preview
    monkeypatch.setattr(
        mesh_step, "launch", lambda *_: pytest.fail("unauthorized launch")
    )
    for changes in [
        {"step_batch": "once"},
        {"max_cells": 999},
        {"wall_seconds": 50},
        {"previous": "other"},
        {"mode": "layered"},
        {"divisions": (20,)},
    ]:
        assert (
            mesh_loop.run_step(**config, **changes, execute=True, approve=digest)[
                "status"
            ]
            == "invalid"
        )
    assert mesh_loop.run_step(**config, execute=True)["status"] == "invalid"
    assert mesh_loop.run_step(**config, approve=digest)["status"] == "invalid"
    assert mesh_loop.run_step(**config, step_batch=None)["status"] == "invalid"
    rejected = invoke(
        capsys,
        ["--replay", tmp_path, "--step-batch", "once", "--project", tmp_path],
        2,
    )
    assert rejected["status"] == "invalid" and "--step-batch" in rejected["reason"]
    paths["astra_python"].write_text("changed", encoding="utf8")
    assert mesh_loop.run_step(**config)["status"] == "invalid"


def test_report(tmp_path, paths, monkeypatch, capsys):
    directory = tmp_path / "install"
    directory.mkdir()
    for key in ("tool_json", "astra_python"):
        paths[key] = paths[key].rename(directory / paths[key].name)
    config = source(tmp_path, paths)
    output = tmp_path / "report.html"
    argv = [
        "--step",
        config["step"],
        "--project",
        config["project"],
        "--step-batch",
        "once",
        "--report",
        output,
    ]
    for k, v in paths.items():
        argv.extend(["--" + k.replace("_", "-"), v])
    token = invoke(capsys, argv)["approval_sha256"]
    args = [*argv, "--execute", "--approve", token]
    statuses = iter(["continue", "passed"])

    def fake_launch(*_):
        return {
            "schema": mesh_step.SCHEMA,
            "status": next(statuses),
            "solver_started": False,
            "attempts": [{}],
            "cells": 2,
            "approval_sha256": token,
        }

    def render(result, path):
        assert result["status"] == "passed" and path == output
        path.write_text("mock", encoding="utf8")
        return {"html": str(path), "record": str(path.with_suffix(".json"))}

    monkeypatch.setattr(mesh_step, "launch", fake_launch)
    monkeypatch.setattr(terminal_report, "write_terminal_report", render)
    assert invoke(capsys, args)["status"] == "continue"
    assert not output.exists()
    result = invoke(capsys, [*args, "--previous", tmp_path / "w" / "mesh-step"])
    assert result["report"]["html"] == str(output) and "attempts" not in result
    assert result["cells"] == 2 and result["approval_sha256"] == token
    assert invoke(capsys, args, 2)["status"] == "invalid"


@pytest.mark.skipif(os.name != "nt", reason="Windows execution guard")
def test_owner(tmp_path, paths):
    # Only start the inert Python fixture. It has no execute() and no native tools.
    root = paths["astra_root"]
    (root / mesh_astra.MESH_API).write_text(
        "def request(*a,**kw): raise ValueError('offline fixture')", encoding="utf8"
    )
    f = root / mesh_binding.PROJECT
    f.write_text(f.read_text(encoding="utf8").splitlines()[1], encoding="utf8")
    for pkg in [root / "backend", (root / mesh_binding.PROJECT).parent]:
        (pkg / "__init__.py").touch()
    manifest(root)
    config = source(tmp_path, {**paths, "astra_python": sys.executable})
    preview = mesh_loop.run_step(**config)
    assert preview["status"] == "preview", preview
    result = mesh_loop.run_step(
        **config, execute=True, approve=preview["approval_sha256"]
    )
    assert result["status"] == "failed" and not result["native_run"]
    assert result["reason"] == "offline fixture", result
    assert result["resource_observation"]["tree_empty"]
    assert result["resource_observation"]["memory_limit_bytes"] == 4 * 1024**3


def test_cad_hold_reports_offending_wall_and_separates_native_gate(plan):
    class Drift(Evidence):
        def execute(self, *args, **kwargs):
            rec = super().execute(*args, **kwargs)
            opt = rec["optimized"]
            opt["coverage"]["relative_area_error"] = {"face": 0.014}
            opt["coverage"]["passed"] = False
            opt["native_quality_passed"] = False
            rec["comparison"]["opening_area_relative_change"] = {"face": -0.020}
            rec["raw"] = rec["raw"].copy()
            rec["raw"]["coverage"] = {
                "passed": True,
                "relative_area_error": {"face": 0.005},
            }
            return rec

    mesh = Drift(["rejected", "ok"])
    result = drive(plan, mesh)
    assert result["status"] == "needs_review" and result["rounds"] == 1
    assert "face" in result["reason"] and "连通域" not in result["reason"]
    assert "native_gate" in result["failed_checks"]
    assert result["standard_ok"] and "standard" not in result["failed_checks"]
    assert "extended" in result["failed_checks"]
    item = result["attempts"][0]["cad_deviations"][0]
    assert item["patch"] == "face" and item["raw_error"] == 0.005
    assert item["final_error"] == 0.014 and item["change_from_raw"] == -0.020
    assert all(
        Path(result["evidence"][k]).is_file()
        for k in ("raw_standard_log", "raw_extended_log")
    )


def test_distinguish_port_from_wall_and_non_area_limits():
    values = {"opening": 0.01, "side": 0.011}
    rec = {
        "geometry": {"faces": {"opening": {"area": 1}, "side": {"area": 0.003}}},
        "raw": {},
        "optimized": {
            "coverage": {
                "relative_area_error": values,
                "center_error": values,
                "bounds_error": {"opening": 0.0105},
            }
        },
        "comparison": {
            "opening_area_relative_change": {"opening": 0.0, "side": -0.012}
        },
    }
    r = mesh_step_evidence._surface_diagnostics(rec, {"inlet": "opening"})
    assert r["port_area_changes"] == {"inlet": 0.0}
    assert [v["role"] for v in r["cad_deviations"]] == ["wall", "wall", "inlet"]
    assert [v["change_from_raw"] for v in r["cad_deviations"]] == [-0.012, None, None]
    d = {
        "quality": {"regions": 2, "coverage_ok": False},
        "cad_error_max": {"relative_volume_error": 0.012},
    }
    assert "连通域" in mesh_step._geometry_hold(
        d
    ) and "体积" in mesh_step._geometry_hold(d)
