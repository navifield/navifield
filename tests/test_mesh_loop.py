"""Offline contract tests. All geometry, audit rows and native calls are synthetic."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from navifield import mesh_astra, mesh_control, mesh_loop


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf8")


def invoke(capsys, argv, code=0):
    assert mesh_loop.main(list(map(str, argv))) == code
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    result = json.loads(lines[0])
    assert not result["solver_started"]
    return result


def test_mutually_exclusive_sources(tmp_path):
    project = tmp_path / "out"
    with pytest.raises(SystemExit) as exc:
        mesh_loop.main(
            ["--step", "a.step", "--replay", "history", "--project", str(project)]
        )
    assert exc.value.code == 2
    assert not project.exists()


@pytest.fixture
def options(tmp_path):
    step = tmp_path / "流体.step"
    step.write_bytes(b"ISO-10303-21; SI_UNIT(.MILLI.,.METRE.); END-ISO-10303-21;")
    root = tmp_path / "tool"
    write(root / mesh_astra.MESH_API, "No imports expected")
    digest = hashlib.sha256((root / mesh_astra.MESH_API).read_bytes()).hexdigest()
    write(
        root / "code.json",
        {"revision": "f" * 40, "files": {mesh_astra.MESH_API: digest}},
    )
    for name in ("checkMesh", "gmshToFoam", "transformPoints", "python"):
        (tmp_path / (name + ".exe")).write_bytes(b"not executable")
    write(tmp_path / "tool.json", {"roots": [str(tmp_path)]})
    return [
        "--step",
        step,
        "--project",
        tmp_path / "out",
        "--astra-root",
        root,
        "--astra-python",
        tmp_path / "python.exe",
        "--tool-json",
        tmp_path / "tool.json",
        "--revision",
        "f" * 40,
        "--mode",
        "layered",
    ]


def test_preview_and_budget_lock(capsys, options, tmp_path, monkeypatch):
    monkeypatch.setattr(mesh_loop, "_launch", lambda *_: pytest.fail("ran native tool"))
    first = invoke(capsys, options)
    assert first["status"] == "preview" and not first["native_run"]
    assert first["mode"] == "layered"
    assert not (tmp_path / "out").exists()
    token = ["--approve", first["approval_sha256"]]
    for suffix in (
        ["--execute"],
        token,
        ["--execute", *token, "--wall-seconds", "55"],
        ["--execute", *token, "--divisions", "10"],
        ["--max-cells", "1000001"],
        ["--max-rounds", "0"],
        ["--revision", "e" * 40],
    ):
        invoke(capsys, [*options, *suffix], 2)
    step = options[1]
    write(
        step.with_suffix(".ports.json"),
        {"cad_sha256": first["cad_sha256"], "ports": [], "evidence_sha256": "d" * 64},
    )
    invoke(capsys, [*options, "--execute", *token], 2)
    step.write_bytes(step.read_bytes().replace(b"MILLI", b"CENTI"))
    invoke(capsys, options, 2)


def test_only_explicit_authorization_enters_worker(capsys, options, monkeypatch):
    token = invoke(capsys, options)["approval_sha256"]

    def launch(plan, approved):
        assert mesh_astra.approval(plan) == token == approved
        assert mesh_astra.prepare(plan) == plan
        return {"status": "passed", "solver_started": False}

    monkeypatch.setattr(mesh_loop, "_launch", launch)
    invoke(capsys, [*options, "--execute", "--approve", token])
    (options[5] / mesh_astra.MESH_API).write_text("changed", encoding="ascii")
    invoke(capsys, [*options, "--execute", "--approve", token], 2)


def historical(sample, rev, ok, parent=None):
    return {
        "sample": sample,
        "revision": rev,
        "state": "complete",
        "parent": parent,
        "jobs": True,
        "source": True,
        "fluid": True,
        "phase_match": True,
        "cad_matches_occt": True,
        "port_match": True,
        "reported": ok,
        "verified": ok,
        "original_admission": ok,
        "cumulative_shape": True,
        "optimized": {
            "standard": True,
            "extended": ok,
            "all_checks": ok,
            "original_gate": ok,
            "original_screen": ok,
            "closed": True,
            "volume": True,
            "face_areas": True,
            "positions": True,
            "port_normals": True,
        },
    }


def test_replay_distinguishes_revisions_and_parent(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(mesh_loop, "_launch", lambda *_: pytest.fail("ran native tool"))
    history = [
        historical("A", "a" * 9, False),
        historical("B", "a" * 9, True),
        historical("A", "b" * 9, False),
        historical("A", "c" * 9, True, "b" * 9),
    ]
    write(tmp_path / "all-mesh.json", history)
    write(
        tmp_path / "defect-counts.json",
        [{"sample": "A", "rev": "b" * 9, "phase": "optimized", "det": 2}],
    )
    write(tmp_path / "node-changes.json", [{"sample": "A", "memory": 9, "saved": 7}])
    args = ["--replay", tmp_path, "--project", tmp_path / "out"]
    result = invoke(capsys, args)
    assert result["records"] == 4 and not result["native_run"]
    assert (result["independent_trials"], result["linked_repairs"]) == (3, 1)
    assert result["passed"] == result["blocked"] == 2
    directory = Path(result["details"])
    summary = json.loads((directory / "history.json").read_text(encoding="utf8"))
    assert summary["node_changes_by_sample"]["A"][0]["saved"] == 7
    detail = json.loads((directory / "trial-003.json").read_text(encoding="utf8"))
    assert detail["defects"]["optimized"]["det"] == 2
    assert invoke(capsys, [*args, "--sample", "B"])["records"] == 1
    invoke(capsys, [*args, "--execute"], 2)
    write(tmp_path / "all-mesh.json", [history[1], history[-1]])
    invoke(capsys, args, 2)
    write(tmp_path / "all-mesh.json", [history[0], history[0]])
    invoke(capsys, args, 2)


@pytest.mark.parametrize("field", ["phase_match", "original_admission"])
def test_replay_rejects_incompatible_history_instead_of_counting_failures(tmp_path, capsys, field):
    old = historical("A", "b" * 9, True)
    del old[field]
    write(tmp_path / "all-mesh.json", [historical("A", "a" * 9, True), old])
    invoke(capsys, ["--replay", tmp_path, "--project", tmp_path / "out"], 2)
    assert not (tmp_path / "out").exists()


class FakeMesh:
    signature = staticmethod(mesh_astra.approval)

    def __init__(self, verdicts):
        self.verdicts = iter(verdicts)
        self.recs = {}
        self.calls = []

    def request(self, path, divisions, refine, corners, adaptive):
        self.calls.append(("generate", divisions))
        return {
            "cad_sha256": "cad",
            "ports": {},
            "divisions": divisions,
            "refine": refine,
            "corners": corners,
            "adaptive": adaptive,
        }

    def repair(self, parent, phase, angle, local):
        self.calls.append(("repair", parent["id"]))
        assert phase == "optimized" and local and not parent.get("parent_mesh")
        return {
            "parent": parent["id"],
            "phase": phase,
            "source": "cad",
            "local": True,
            "polish": True,
            "files": {
                k: parent["outputs"][mesh_control._POLY + k]
                for k in mesh_control._FILES
            },
            "sets": {"cellDeterminant": "set"},
        }

    def execute(self, root, revision, source, req, tool, notify, stop):
        assert not stop()
        verdict = next(self.verdicts)
        if verdict == "failed":
            raise RuntimeError("fixture job failure")
        ok = verdict not in ("rejected", "duplicate")
        rid = str(len(self.recs) + 1)
        notify("mesh progress")
        opt = {
            "cells": 50,
            "regions": 1,
            "max_non_ortho": 81 if verdict == "angle" else 77,
            "max_skewness": 1.1,
            "min_volume_m3": 0.01,
            "screen": ok,
            "passed": ok,
            "native_quality_passed": True,
            "extended_ok": ok,
            "coverage": {"passed": True},
            "issues": [],
        }
        outputs = {
            "source.step": "cad",
            mesh_control._POLY + "sets/cellDeterminant": "set",
        }
        for name in mesh_control._FILES:
            outputs[mesh_control._POLY + name] = "1" if verdict == "duplicate" else rid
        stages = []
        for phase in ("raw", "optimized"):
            for log in ("checkMesh.log", "checkMesh-extended.log"):
                digest = phase + log
                outputs[phase + "/" + log] = digest
                stages.append(
                    {
                        "phase": phase,
                        "app": "checkMesh",
                        "log_sha": digest,
                        "outcome": {
                            "exit_code": 0,
                            "isolation": {
                                "remaining_job_processes": 0,
                                "cleanup_status": "PASS",
                            },
                        },
                    }
                )
        if verdict == "missing":
            stages.pop()
        rec = {
            "id": rid,
            "status": "complete",
            "revision": revision,
            "approved": self.signature(req),
            "owner": {"job_id": rid, "job_status": "complete"},
            "jobs": [{"job_id": rid}],
            "stages": stages,
            "outputs": outputs,
            "fields_bound": False,
            "quality_passed": ok,
            "raw": opt,
            "optimized": opt,
            "comparison": {"passed": ok},
        }
        if "parent" in req:
            rec.update(
                local=True,
                parent_mesh=req["parent"],
                parent_phase="optimized",
                input_mesh=req["files"],
            )
        self.recs[rid] = rec
        return rec

    def reopen(self, root, rid):
        return self.recs[rid]

    def defect_counts(self, root, rec, phase):
        return {"bad": 0 if rec["quality_passed"] else 2}

    def changed_points(self, root, rec):
        return 1

    def compare_mesh(self, raw, opt):
        return {"passed": True}


def simulate(tmp_path, verdicts, **kwargs):
    plan = {
        "mode": "layered",
        "divisions": [32],
        "max_rounds": 2,
        "max_cells": 100,
        "wall_seconds": 30,
        "revision": "abc",
        "step": "in.step",
        "ports_sha256": None,
        "cad_sha256": "cad",
    }
    plan.update(kwargs)
    mesh = FakeMesh(verdicts)
    result = mesh_control.drive(
        mesh, {}, plan, tmp_path, time.monotonic(), lambda data: data
    )
    assert not result["solver_started"]
    return result, mesh.calls


def test_original_job_api_and_repair(tmp_path):
    result, calls = simulate(tmp_path, ["rejected", "ok"])
    assert calls == [("generate", 32), ("repair", "1")]
    assert result["status"] == "passed" and result["rounds"] == 2
    assert len(list(tmp_path.glob("round-*.json"))) == 2


def test_does_not_make_a_repaired_mesh_a_parent(tmp_path):
    result, calls = simulate(
        tmp_path, ["rejected", "rejected", "ok"], divisions=[32, 45], max_rounds=3
    )
    assert calls == [("generate", 32), ("repair", "1"), ("generate", 45)]
    assert result["status"] == "passed" and result["rounds"] == 3


@pytest.mark.parametrize(
    "verdicts,kwargs,status",
    [
        (["rejected", "duplicate"], {}, "stalled"),
        (["rejected"], {"max_rounds": 1}, "budget_exhausted"),
        (["ok"], {"max_cells": 49}, "budget_exhausted"),
        ([], {"wall_seconds": 0}, "budget_exhausted"),
        (["failed"], {}, "failed"),
        (["missing"], {}, "failed"),
        (["angle"], {"max_rounds": 1}, "budget_exhausted"),
    ],
)
def test_failure_stall_and_limits(tmp_path, verdicts, kwargs, status):
    result, _ = simulate(tmp_path, verdicts, **kwargs)
    assert result["status"] == status


@pytest.mark.skipif(os.name != "nt", reason="Astra targets local Windows")
def test_isolated_worker_reaches_only_synthetic_request(tmp_path, options, capsys):
    """Exercise the actual process boundary but provide no executable mesh operation."""
    root = options[5]
    hashes = {
        name: hashlib.sha256((tmp_path / (name + ".exe")).read_bytes()).hexdigest()
        for name in ("checkMesh", "gmshToFoam", "transformPoints")
    }
    sources = {
        "backend/__init__.py": "",
        "backend/diagnostic_viewer/__init__.py": "",
        mesh_astra.MESH_API: "def request(*args, **kwargs):\n    print('tool-progress')\n    raise RuntimeError('synthetic request')\n",
        "backend/diagnostic_viewer/astra_project.py": "BINS = " + repr(hashes) + "\n",
    }
    for name, body in sources.items():
        (root / name).write_bytes(body.encode())
    write(
        root / "code.json",
        {
            "revision": "f" * 40,
            "files": {
                k: hashlib.sha256(v.encode()).hexdigest() for k, v in sources.items()
            },
        },
    )
    options[7] = sys.executable
    first = invoke(capsys, options)
    result = invoke(
        capsys, [*options, "--execute", "--approve", first["approval_sha256"]], 2
    )
    assert result["status"] == "failed"
    assert result["reason"] == "synthetic request"
    assert result["native_run"] is False
    folder = Path(result["details"])
    assert "tool-progress" in (folder / "worker.log").read_text(encoding="utf8")
    assert (folder / "failure-01.json").exists()


def test_reopen_mismatch_stops_before_another_trial(tmp_path, monkeypatch):
    original = FakeMesh.reopen
    count = 0

    def changed(mesh, root, rid):
        nonlocal count
        count += 1
        record = original(mesh, root, rid)
        return record if count == 1 else {**record, "approved": "different"}

    monkeypatch.setattr(FakeMesh, "reopen", changed)
    result, calls = simulate(tmp_path, ["rejected", "ok"], divisions=[32, 45])
    assert calls == [("generate", 32)]
    assert result["status"] == "failed"


def test_no_local_method_is_a_review_stop(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError("unsupported parent")

    monkeypatch.setattr(FakeMesh, "repair", refuse)
    result, calls = simulate(tmp_path, ["rejected"])
    assert calls == [("generate", 32)]
    assert result["status"] == "needs_review"
    assert (tmp_path / "repair-hold-02.json").exists()
