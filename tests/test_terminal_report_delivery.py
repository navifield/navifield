"""Publication and offline verification of synthetic transient and STEP evidence."""

import hashlib
import json
from pathlib import Path

import pytest

from navifield.terminal_report import (
    report_paths,
    verify_terminal_report,
    write_terminal_report,
)


def transient():
    keys = (
        "process",
        "end",
        "complete",
        "timestep",
        "target",
        "step_count",
        "courant",
        "residuals",
        "continuity",
        "flow",
    )
    return {
        "schema": "navifield.watch/1",
        "solver_started": False,
        "convergence_verified": False,
        "solver": "pimpleFoam",
        "axis": "physical_time",
        "event": "end_marker",
        "end_seen": True,
        "source": "log.pimpleFoam",
        "log_path": "run/log.pimpleFoam",
        "exit_path": "run/exit.json",
        "events_path": "events.jsonl",
        "stall_s": 300,
        "timeout_s": 3000,
        "first_time_s": 0.0001,
        "time_s": 0.002,
        "steps": 20,
        "completed_steps": 20,
        "target_time_s": 0.002,
        "first_delta_t_s": 1e-4,
        "min_delta_t_s": 1e-4,
        "max_delta_t_s": 1e-4,
        "delta_t_s": 1e-4,
        "dt_verified": True,
        "target_reached": True,
        "log_complete": True,
        "last_complete_time_s": 0.002,
        "clock_s": 12,
        "execution_s": 11.156,
        "timing_time_s": 0.002,
        "peak_co": 0.8397,
        "max_co": 1,
        "first_co": 0.8123,
        "co": 0.8155,
        "outer_iterations": 1,
        "pimple_nonconverged_steps": 0,
        "residuals": {
            name: {
                "initial": 3e-7,
                "final": 5e-10,
                "iterations": 4,
                "solves": 2 if name == "p" else 1,
                "max_initial": 2.35e-5 if name == "p" else 3e-7,
            }
            for name in ("Ux", "Uy", "Uz", "p", "k", "omega")
        },
        "continuity": {"sum_local": 1.2e-10, "global": -2e-12, "cumulative": 3e-9},
        "process_verified": True,
        "process": {
            "cells": 256,
            "check_mesh_ok": True,
            "job_empty": True,
            "exit_code": 0,
            "elapsed_s": 13.11,
            "solver_started": True,
            "reason": "completed",
            "log_sha256": "d" * 64,
        },
        "observed_log_sha256": "d" * 64,
        "transient_check": {
            "status": "passed",
            "reason": "已核对终态",
            "checks": dict.fromkeys(keys, True),
            "expected_dt_s": 1e-4,
            "expected_steps": 20,
            "engineering_validated": False,
        },
        "flow_check": {
            "passed": True,
            "inlet_mL_min": 12.34,
            "outlet_mL_min": 12.339999,
            "flow_error": 8.1e-8,
            "body_flux_error": 4.2e-8,
            "fields_sha256": "e" * 64,
        },
        "evidence": {
            "bytes": 11278,
            "first_time_line": 70,
            "last_time_line": 330,
            "peak_co_line": 195,
            "end_line": 346,
        },
    }


def step():
    q = {
        "standard_ok": True,
        "extended_ok": True,
        "coverage_ok": True,
        "quality_passed": True,
        "comparison_ok": True,
        "regions": 1,
    }
    m = {
        "cells": 256,
        "min_volume_m3": 7e-13,
        "max_non_ortho": 42.15,
        "max_skewness": 1.635,
    }
    d = {"警示面": 0}
    trial = {
        "action": "generate",
        "id": "sample",
        "method": "layered",
        "jobs": ["job"],
        "quality": q,
        "failed_checks": [],
        "raw": {**m, **q, "max_non_ortho": 64.7, "defects": {"警示面": 14}},
        **m,
        "defects": d,
        "internal_repair": {
            "ring_repairs": 2,
            "polish_steps": 8,
            "moved_in_memory": 23,
        },
        "cad_error_max": {
            "relative_area_error": 0.0023,
            "relative_volume_error": 0.0015,
        },
        "evidence": {
            "round_file": "work/round-01.json",
            "audit": "work/audit.json",
            "standard_log": "checkMesh.log",
            "extended_log": "checkMesh-extended.log",
        },
        "audit_sha256": "f" * 64,
    }
    return {
        "schema": "navifield.step-mesh/1",
        "status": "passed",
        "solver_started": False,
        "native_run": True,
        "reason": "已核对网格",
        "mesh_id": "sample",
        "rounds": 1,
        "max_rounds": 3,
        "max_cells": 1024,
        "elapsed_seconds": 32.5,
        "wall_seconds": 1200,
        "source": "trial.step",
        "details": "work",
        "approval_sha256": "a" * 64,
        "step_sha256": "b" * 64,
        "failed_checks": [],
        "defects": d,
        **m,
        **q,
        "ports": {"inlet": "P1"},
        "port_orientation_preserved": True,
        "cad_face_count": 12,
        "attempts": [trial],
        "toolchain": {"revision": "c" * 40, "binaries": {"checkMesh": "d" * 64}},
    }


@pytest.mark.parametrize("factory", [step, transient])
def test_check_pair_without_touching_any_source(tmp_path, factory):
    out = tmp_path / "复核.html"
    pair = report_paths(out)
    result = factory()
    summary = write_terminal_report(result, out)
    assert not summary["reused"] and summary["pair_verified"]
    assert not summary["missing"] and "evidence" in summary["covered"]
    assert len(json.dumps(summary, ensure_ascii=False)) < 2000
    assert set(tmp_path.iterdir()) == set(pair)
    assert json.loads(pair[1].read_bytes()) == result
    before = [p.stat().st_mtime_ns for p in pair]
    for path, key in zip(pair, ("html_sha256", "json_sha256")):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == summary[key]
        verified = verify_terminal_report(
            path, expected_sha256=summary["json_sha256"].upper()
        )
        assert verified == {**summary, "reused": True, "expected_sha256_matched": True}
    assert [p.stat().st_mtime_ns for p in pair] == before


def test_transient_visible_metrics_and_scope(tmp_path):
    row = transient()
    summary = write_terminal_report(row, tmp_path / "first")
    html = Path(summary["html"]).read_text("utf8")
    assert (
        summary["status"] == "end_marker"
        and summary["transient_check"]["status"] == "passed"
    )
    assert not summary["solver_started"] and summary["process"]["solver_started"]
    for key in (
        "时间步长",
        "0.8397",
        "0.8123",
        "0.8155",
        "运行条件通过",
        "求解次数",
        "PIMPLE",
        "omega",
        "2.35e-05",
        "-2e-12",
        "入口流量（mL/min）",
        "12.339999",
        "8.1e-08",
        "时间步精度",
        "计时对应物理时刻",
        "11.156",
        "195",
        "events.jsonl",
        "log.pimpleFoam",
        "e" * 64,
    ):
        assert key in html
    assert "首个迭代号" not in html


def test_step_raw_comparison_and_evidence(tmp_path):
    out = tmp_path / "产品网格.json"
    s = write_terminal_report(step(), out)
    html = Path(s["html"]).read_text("utf8")
    for key in (
        "STEP",
        "内置调整",
        "Astra",
        "checkMesh-extended.log",
        "0.0023",
        "64.7",
        "42.15",
        "7e-13",
        "7e-13",
        "m³",
        "未通过项",
        "警示面",
        "14",
        "端口方向保持",
        "d" * 64,
        "round-01.json",
        "网格独立性",
        "audit.json",
    ):
        assert key in html
    assert s["cells"] == 256 and s["status"] == "passed" and "attempts" not in s


@pytest.mark.parametrize("extension", [".html", ".json"])
def test_tamper_or_incomplete_never_overwrites(tmp_path, extension):
    row = transient()
    out = tmp_path / "result"
    write_terminal_report(row, out)
    path = out.with_suffix(extension)
    old = path.read_bytes()
    new = old.replace(b"12.339999", b"99.999999")
    assert new != old
    path.write_bytes(new)
    with pytest.raises(ValueError):
        verify_terminal_report(out)
    with pytest.raises(FileExistsError):
        write_terminal_report(row, out)
    assert path.read_bytes() == new
    path.unlink()
    with pytest.raises(FileNotFoundError):
        verify_terminal_report(out)
    assert not path.exists()


def test_external_digest_and_duplicate_key(tmp_path):
    out = tmp_path / "r"
    s = write_terminal_report(step(), out)
    peer = tmp_path / "sub" / "r"
    bad = step()
    bad["reason"] = "changed"
    write_terminal_report(bad, peer)
    assert verify_terminal_report(peer)["expected_sha256_matched"] is None
    with pytest.raises(ValueError):
        verify_terminal_report(peer, expected_sha256=s["json_sha256"])
    row = out.with_suffix(".json")
    row.write_bytes(b'{"status":"failed",' + row.read_bytes()[1:])
    with pytest.raises(ValueError):
        verify_terminal_report(out)


def test_failed_event_has_no_implied_acceptance(tmp_path):
    row = transient()
    row["transient_check"].update(
        status="incomplete", missing=["flow"], reason="缺少通量"
    )
    row["transient_check"]["checks"]["flow"] = False
    del row["flow_check"]
    s = write_terminal_report(row, tmp_path / "incomplete")
    doc = Path(s["html"]).read_text("utf8")
    assert "未核验" in doc and "运行证据不足" in doc
    assert "flow_check" in s["missing"] and "flow" in s["transient_check"]["missing"]
    row["transient_check"].update(status="failed", reason="日志异常")
    row.update(event="fatal", diagnostic="<script>", end_seen=False)
    s = write_terminal_report(row, tmp_path / "failure")
    doc = Path(s["html"]).read_text("utf8")
    assert "运行条件未通过" in doc and "&lt;script&gt;" in doc and "<script>" not in doc
    assert verify_terminal_report(s["record"])["status"] == "fatal"


@pytest.mark.parametrize(
    "status",
    ["needs_review", "budget_exhausted", "stalled", "failed", "cancelled", "continue"],
)
def test_partial_step_shows_prior_attempts(tmp_path, status):
    row = step()
    row.update(status=status, reason="证据不完整")
    row["attempts"].append(
        {
            "id": "child",
            "action": "repair_local",
            "changed_points": 33,
            "parent_mesh": "sample",
        }
    )
    s = write_terminal_report(row, tmp_path / "partial")
    doc = Path(s["html"]).read_text("utf8")
    assert "独立局部修复" in doc and "33" in doc and "当前未放行" in doc
    assert (
        "evidence" in s["missing"]
        and verify_terminal_report(s["html"])["status"] == status
    )


@pytest.mark.parametrize(
    "factory,change",
    [
        (step, {"cells": 0}),
        (step, {"coverage_ok": False}),
        (step, {"max_cells": 5}),
        (step, {"mesh_id": "wrong"}),
        (step, {"failed_checks": ["CAD"]}),
        (transient, {"log_complete": False}),
        (transient, {"peak_co": 1.1}),
        (transient, {"end_seen": False}),
        (transient, {"process_verified": False}),
    ],
)
def test_contradictions_never_pass(tmp_path, factory, change):
    with pytest.raises(ValueError):
        write_terminal_report({**factory(), **change}, tmp_path / "contradiction")
    assert not list(tmp_path.iterdir())
