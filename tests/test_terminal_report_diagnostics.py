"""Offline checks for per-face STEP evidence and per-step PIMPLE residuals."""

import json
from pathlib import Path

import pytest

from navifield.terminal_report import verify_terminal_report, write_terminal_report


def _step():
    metrics = {
        "cells": 812,
        "max_non_ortho": 56,
        "min_volume_m3": 2e-10,
        "max_skewness": 1.8,
    }
    quality = {
        "standard_ok": True,
        "extended_ok": True,
        "coverage_ok": True,
        "comparison_ok": True,
        "quality_passed": True,
        "regions": 1,
    }
    trial = dict(
        id="example",
        action="generate",
        quality=quality,
        failed_checks=[],
        raw={"standard_ok": True, "extended_ok": False},
        evidence={"standard_log": "opt/a.log", "extended_log": "opt/b.log"},
        **metrics,
    )
    return dict(
        schema="navifield.step-mesh/1",
        status="passed",
        native_run=True,
        solver_started=False,
        rounds=1,
        mesh_id=trial["id"],
        attempts=[trial],
        failed_checks=[],
        **quality,
        **metrics,
    )


def _html(row, dest):
    summary = write_terminal_report(row, dest)
    assert verify_terminal_report(dest, expected_sha256=summary["json_sha256"])[
        "pair_verified"
    ]
    assert json.loads(Path(summary["record"]).read_bytes()) == row
    return Path(summary["html"]).read_text("utf-8")


def _hold(row, *failed):
    row.update(status="needs_review", reason="复核几何")
    trial = row["attempts"][-1]
    for obj in (row, trial["quality"]):
        obj.update(
            native_gate=False,
            extended_ok=False,
            quality_passed=False,
            coverage_ok=False,
        )
    row["failed_checks"] = trial["failed_checks"] = list(failed)
    return trial


def test_cad_baselines_and_interior_changes(tmp_path):
    row = _step()
    t = _hold(row, "native_gate", "extended", "coverage")
    t["raw"]["native_gate"] = False
    t["internal_repair"] = {"flips": {"3to2": 2, "2to3": 4}, "fans": 3}
    t["cad_deviations"] = [
        {
            "patch": "wall<7>",
            "role": "wall",
            "metric": "relative_area_error",
            "raw_error": 0.004,
            "final_error": 0.0143212345,
            "limit": 0.01,
            "change_from_raw": -0.018,
            "area_mm2": 0.023,
        },
        {
            "patch": "out",
            "role": "outlet",
            "metric": "center_error",
            "final_error": 0.02,
            "change_from_raw": None,
            "raw_error": None,
            "limit": None,
        },
        {
            "patch": "in",
            "role": "inlet",
            "metric": "bounds_error",
            "final_error": 0.005,
            "limit": 0.005,
        },
    ]
    t["port_area_changes"] = {"inlet": 0.0, "outlet": -3.2e-6}
    t["evidence"].update(raw_standard_log="raw/a.log", raw_extended_log="raw/b.log")
    html = _html(row, tmp_path / "result")
    for label in (
        "当前未放行",
        "网格只有 1 个连通区域，CAD 覆盖未达标",
        "原生质量综合判定",
        "wall&lt;7&gt;",
        "壁面",
        "CAD 面积（mm²）",
        "0.023",
        "0.004",
        "0.0143212345",
        "-0.018",
        "相对面积误差",
        "归一化中心偏差",
        "归一化包围盒偏差",
        "0.02</td><td>未提供</td><td>未核验",
        "0.005</td><td>0.005</td><td>通过",
        "入口</th><td>0.0",
        "出口</th><td>-3.2e-06",
        "3→2 拓扑翻转次数",
        "2→3 拓扑翻转次数",
        "已完成独立局部修复轮数</th><td>0",
        *t["evidence"].values(),
    ):
        assert label in html
    assert "wall<7>" not in html


@pytest.mark.parametrize("old", [True, False])
def test_log_success_does_not_conflict_with_failed_native_gate(tmp_path, old):
    row = _step()
    _hold(row, "standard" if old else "native_gate", "extended")
    html = _html(row, tmp_path / "legacy")
    assert "标准 checkMesh</th><td>通过" in html
    assert html.count("未通过项</th><td>原生质量综合判定、扩展 checkMesh") == 2
    assert "原始标准检查日志" not in html
    assert "CAD 面偏差定位" not in html and "指定端口的面积相对变化" not in html


def test_true_standard_failure_and_separate_repair(tmp_path):
    row = _step()
    t = _hold(row, "standard", "native_gate", "extended")
    row["standard_ok"] = t["quality"]["standard_ok"] = False
    row["attempts"].append({"action": "repair_local", "id": "retry"})
    row.update(rounds=2, status="failed")
    html = _html(row, tmp_path / "repair")
    assert "未通过项</th><td>标准 checkMesh、原生质量综合判定" in html
    assert "已完成生成轮数</th><td>1" in html
    assert "已完成独立局部修复轮数</th><td>1" in html


def test_legacy_success_without_native_gate_and_explicit_contradictions(tmp_path):
    row = _step()
    doc = _html(row, tmp_path / "old")
    assert "原生质量综合判定" not in doc and "已完成独立局部修复轮数" not in doc
    t = row["attempts"][0]
    t["quality"]["native_gate"] = False
    with pytest.raises(ValueError, match="Inconsistent STEP"):
        write_terminal_report(row, tmp_path / "rejected")
    t["quality"]["native_gate"] = True
    t["cad_deviations"] = [{"final_error": 0.011, "limit": 0.01}]
    with pytest.raises(ValueError, match="Inconsistent STEP"):
        write_terminal_report(row, tmp_path / "rejected")


@pytest.mark.parametrize(
    ("event", "scope"), [("end_marker", "末步"), ("fatal", "当前步")]
)
def test_pimple_maximum_is_limited_to_one_observed_step(tmp_path, event, scope):
    row = {
        "schema": "navifield.watch/1",
        "solver": "pimpleFoam",
        "solver_started": False,
        "max_abs_residual": 0.02345,
        "event": event,
        "end_seen": event == "end_marker",
    }
    html = _html(row, tmp_path / "monitor")
    assert scope + "最大初始残差" in html and "0.02345" in html
    assert "数据源自报最大绝对残差" not in html
