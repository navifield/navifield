"""All inputs are synthetic. No CAD, solver, browser or network usage."""

import hashlib
import json
from pathlib import Path

import pytest

from navifield.terminal_report import report_paths, write_terminal_report


def monitor(**changes):
    return dict(
        {
            "schema": "navifield.watch/1",
            "event": "end_marker",
            "checks": 5,
            "solver_started": False,
            "convergence_verified": False,
            "source": "solver.log",
            "solver": "simpleFoam",
            "axis": "iteration",
            "first_iteration": 81,
            "last_iteration": 95,
            "steps": 15,
            "end_seen": True,
            "residuals": {"Ux": {"initial": 1e-6, "final": 1e-9, "iterations": 2}},
            "continuity": {"sum_local": 3e-8, "global": 2e-10, "cumulative": -9e-9},
            "evidence": {"bytes": 13200, "first_iteration_line": 9, "end_line": 271},
            "alerts": ["allow_system_operations"],
            "reported_converged_iteration": 95,
            "timing_iteration": 94,
            "clock_s": 12,
            "execution_s": 9.3,
        },
        **changes,
    )


def mesh(**changes):
    return dict(
        {
            "schema": "navifield.mesh-block/1",
            "status": "passed",
            "rounds_used": 2,
            "native_run": True,
            "solver_started": False,
            "reason": "mesh checks recorded",
            "baseline": {
                "cells": 120,
                "max_aspect_ratio": 7.2,
                "max_non_orthogonality_deg": 2.3,
            },
            "final": {
                "cells": 120,
                "max_aspect_ratio": 3.7,
                "min_volume_m3": 1.5e-11,
                "min_face_weight": 0.40,
                "min_volume_ratio": 0.75,
                "max_non_orthogonality_deg": 0.0,
                "max_skewness": 0.0001,
                "standard_ok": True,
                "extended_ok": True,
                "boundary_faces": {"outer": 200, "plane": 10},
            },
        },
        **changes,
    )


def html(summary):
    return Path(summary["html"]).read_text(encoding="utf-8")


def test_result_is_compact_and_preserves_both_artifacts(tmp_path):
    name = tmp_path / "新目录" / "监测"
    result = monitor()
    summary = write_terminal_report(result, name)
    assert summary["schema"] == "navifield.terminal-report/1" and not summary["reused"]
    assert summary["status"] == summary["event"] == "end_marker"
    assert summary["steps"] == 15 and summary["last_iteration"] == 95
    assert not summary["convergence_verified"] and "residuals" not in summary
    document = html(summary)
    assert all(
        text in document
        for text in (
            "本段迭代记录数",
            "求解器自报收敛迭代号",
            "首个迭代号",
            "末个迭代号",
            "线性迭代次数",
            "计时对应迭代号",
            "连续性误差",
            "-9e-09",
            "Ux",
            "271",
            "不能单独证明",
        )
    )
    assert "物理时刻" not in document
    report, record = report_paths(name)
    data = record.read_text(encoding="utf-8")
    assert json.loads(data) == result
    assert hashlib.sha256(data.encode()).hexdigest() in document
    assert set(name.parent.iterdir()) == {report, record}
    times = [p.stat().st_mtime_ns for p in (report, record)]
    for path in (record, report):
        assert write_terminal_report(dict(reversed(list(result.items()))), path)[
            "reused"
        ]
    assert times == [p.stat().st_mtime_ns for p in (report, record)]
    with pytest.raises(FileExistsError):
        write_terminal_report(monitor(steps=66), name)
    with pytest.raises(FileExistsError):
        write_terminal_report(result, name, title="不同的标题")
    assert html(summary) == document and record.read_text(encoding="utf-8") == data


def test_mesh_units_and_limits(tmp_path):
    summary = write_terminal_report(mesh(), tmp_path / "study.html")
    document = html(summary)
    assert summary["native_run"] and summary["cells"] == 120
    assert summary["rounds_used"] == 2 and summary["status"] == "passed"
    for token in (
        "基准",
        "最近已核对轮次",
        "边界面数",
        "扩展检查通过",
        "°",
        "m³",
        "无量纲",
        "1.5e-11",
        "7.2",
        "3.7",
        "未提供",
        "不能证明",
    ):
        assert token in document
    assert "收敛已通过" not in document


@pytest.mark.parametrize(
    "status",
    [
        "preview",
        "budget_exhausted",
        "needs_decision",
        "failed",
        "invalid",
        "continue",
        "cancelled",
    ],
)
def test_missing_mesh_is_not_a_pass(tmp_path, status):
    summary = write_terminal_report(
        mesh(status=status, baseline=None, final=None, native_run=False),
        tmp_path / "mesh.json",
    )
    assert summary["status"] == status and summary["cells"] is None
    assert "背景网格检查通过" not in html(summary)


def test_batch_separates_axes_and_undeclared_units(tmp_path):
    record = {
        "schema": "navifield.watch.batch/1",
        "event": "fatal",
        "solver_started": False,
        "convergence_verified": False,
        "checks": 20,
        "waited_s": 5.4,
        "rows": [
            monitor(event="fatal", message="aborted"),
            {
                "source": "batch.json",
                "event": "snapshot",
                "done": 3,
                "total": 7,
                "case": "part A",
                "active_step": 35,
                "steps_total": 200,
                "time_s": 0.032,
            },
            {
                "source": "flow.csv",
                "event": "sample_target",
                "samples": 3,
                "value_column": 7,
                "mean": 32.45,
                "last": 33.3,
            },
        ],
    }
    summary = write_terminal_report(record, tmp_path / "读回")
    content = html(summary)
    assert summary["status"] == "fatal" and summary["sources"] == 3
    assert all(
        key in content
        for key in (
            "flow.csv",
            "32.45",
            "33.3",
            "当前工况",
            "末个物理时刻",
            "源列单位未声明",
            "aborted",
            "日志报告致命错误",
        )
    )
    assert "Pa" not in content and "samples" not in summary


@pytest.mark.parametrize("success", [True, False])
def test_external_host_and_monitor_are_distinct(tmp_path, success):
    record = monitor(
        process={
            "exit_code": 0 if success else 1,
            "job_empty": success,
            "elapsed_s": 2.3456,
            "check_mesh_ok": True,
            "cells": 48,
            "solver_started": True,
            "reason": "external",
            "log_sha256": "f" * 64,
        },
        process_verified=success,
    )
    summary = write_terminal_report(record, tmp_path / "run")
    doc = html(summary)
    assert summary["process"]["solver_started"] and not summary["solver_started"]
    assert (
        summary["process_verified"] == success and not summary["convergence_verified"]
    )
    assert all(
        key in doc
        for key in (
            "外部作业记录",
            "进程退出码",
            "2.3456",
            "宿主已启动求解器",
            "监测工具未启动求解器",
            "f" * 64,
        )
    )
    assert ("监测事件不能代替作业验收" in doc) != success


def test_no_untrusted_links_or_rendered_markup(tmp_path):
    attack = '<script>alert("test")</script>'
    summary = write_terminal_report(
        monitor(source=attack, message=attack, reason=attack, alerts=[attack]),
        tmp_path / "escape",
        title=attack,
    )
    doc = html(summary)
    assert "<script" not in doc and "&lt;script&gt;" in doc
    assert not any(token in doc for token in ("<iframe", "<link", "src=", "href="))


@pytest.mark.parametrize(
    "obj",
    [
        mesh(native_run=False),
        mesh(final={"cells": 0}),
        mesh(final={"cells": 1, "min_volume_m3": -1}),
        monitor(solver_started=True),
        monitor(convergence_verified=True),
        monitor(mean=float("nan")),
        monitor(schema="unsupported"),
        monitor(schema="navifield.watch.batch/1", rows=[]),
        monitor(residuals={"p": "bad"}),
        monitor(continuity="invalid"),
        monitor(process_verified=True),
    ],
)
def test_inconsistent_or_malformed_results_do_not_publish(tmp_path, obj):
    with pytest.raises((TypeError, ValueError)):
        write_terminal_report(obj, tmp_path / "output")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("extension", [".json", ".html"])
def test_never_clobber_existing_user_file(tmp_path, extension):
    target = tmp_path / ("trial" + extension)
    target.write_text("existing", encoding="utf8")
    with pytest.raises(FileExistsError):
        write_terminal_report(monitor(), target)
    assert target.read_text(encoding="utf8") == "existing" and list(
        tmp_path.iterdir()
    ) == [target]


def test_reject_ambiguous_or_linked_destination(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        report_paths(tmp_path / "foo" / ".." / "ignore")
    with pytest.raises(ValueError):
        report_paths(tmp_path / "run.txt")
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p == tmp_path or original(p))
    with pytest.raises(ValueError):
        write_terminal_report(mesh(), tmp_path / "subdir" / "report")
