"""Synthetic ASCII case and synthetic logs only. All native launch paths are replaced."""

from __future__ import annotations

import itertools
import json
import math
import tempfile
from pathlib import Path

import pytest

from navifield import mesh_block as controller
from navifield import mesh_block_audit as quality
from navifield import mesh_block_dict as geometry
from navifield import mesh_block_native as native

BLOCK = """FoamFile
{ version 2.0; format ascii; class dictionary; location "system"; object blockMeshDict; }
scale 0.001;
vertices ((0 0 0)(8.2 0 0)(8.2 8.8 0)(0 8.8 0)(0 0 12)(8.2 0 12)(8.2 8.8 12)(0 8.8 12));
blocks ( hex (0 1 2 3 4 5 6 7) (8 8 6)
simpleGrading (((3.6 3 1) (1 2 1) (3.6 3 1)) ((3.9 3 1) (1 2 1) (3.9 3 1)) ((3.6 3 1)(8.4 3 1))) );
edges ();
boundary (
outer { type wall; faces ((4 5 6 7)(0 1 5 4)(2 3 7 6)(1 2 6 5)(3 0 4 7)); }
plane { type symmetryPlane; faces ((0 3 2 1)); }
);
"""


def fixture_grid(folder, block, g):
    nx, ny, nz = block["counts"]
    cells = nx * ny * nz
    coords = geometry.lines(block, g)
    widths = [[b - a for a, b in itertools.pairwise(v)] for v in coords]
    jump = max(max(a / b, b / a) for v in widths for a, b in itertools.pairwise(v))
    min_vol = math.prod(min(v) for v in widths)
    total = math.prod(sum(v) for v in widths)
    mesh = folder / "case/constant/polyMesh"
    mesh.mkdir(parents=True)

    def field(name, kind, count, body):
        (mesh / name).write_text(
            f"FoamFile {{ version 2.0; format ascii; class {kind}; object {name}; }}\n{count}\n(\n{body}\n)\n",
            encoding="ascii",
        )

    field(
        "points",
        "vectorField",
        math.prod(map(len, coords)),
        "\n".join(
            f"({x:.14g} {y:.14g} {z:.14g})" for x, y, z in itertools.product(*coords)
        ),
    )
    # Lightweight owner/neighbour inventory. No simulated solver fields.
    internal = (nx - 1) * ny * nz + nx * (ny - 1) * nz + nx * ny * (nz - 1)
    start = internal
    portions = []
    for name, (count, kind) in block["patches"].items():
        portions.append(f"{name} {{ type {kind}; nFaces {count}; startFace {start}; }}")
        start += count
    field("boundary", "polyBoundaryMesh", len(portions), "\n".join(portions))
    field("owner", "labelList", start, " ".join(str(i % cells) for i in range(start)))
    field(
        "neighbour",
        "labelList",
        internal,
        " ".join(str((i + 1) % cells) for i in range(internal)),
    )
    field("faces", "faceList", start, "")
    (folder / "blockMesh.log").write_text("SYNTHETIC\nEnd\n", encoding="ascii")
    common = f"""SYNTHETIC
cells: {cells}
Number of regions: 1 (OK).
Face vertices OK.
Max aspect ratio = 5.6 OK.
Min volume = {min_vol:.6g}. Max volume = 1e-8. Total volume = {total:.6g}. Cell volumes OK.
Mesh non-orthogonality Max: 0 average: 0
Non-orthogonality check OK.
Face pyramids OK.
Max skewness = 1e-08 OK.
"""
    extra = f"Face interpolation weight : minimum: {1 / (1 + jump):.6g} average: 0.4\nFace volume ratio : minimum: {1 / jump:.6g} average: 0.9\n"
    for name, suffix in (("standard", ""), ("extended", extra)):
        (folder / (name + ".log")).write_text(
            common + suffix + "Mesh OK.\nEnd\n", encoding="ascii"
        )
    for stage, _, _ in native.JOBS:
        (folder / stage).mkdir()
        (folder / stage / "owner.json").write_text(
            '{"synthetic":true}', encoding="ascii"
        )


@pytest.fixture
def args(tmp_path, monkeypatch):
    dictionary = tmp_path / "source/system/blockMeshDict"
    dictionary.parent.mkdir(parents=True)
    dictionary.write_text(BLOCK, encoding="ascii")
    (dictionary.parent / "controlDict").write_text("DO_NOT_COPY", encoding="ascii")
    monkeypatch.setattr(native, "tools", lambda _: ({"synthetic": True}, {}))

    def fake(folder, plan, block, g, deadline):
        system = folder / "case/system"
        system.mkdir(parents=True)
        for name, raw in native.deck(block, g).items():
            assert b"DO_NOT_COPY" not in raw
            (system / name).write_bytes(raw)
        fixture_grid(folder, block, g)
        return quality.mesh_files(folder / "case")

    monkeypatch.setattr(native, "generate", fake)
    with tempfile.TemporaryDirectory() as work:
        yield {
            "dictionary": dictionary,
            "project": Path(work) / "run",
            "tool_json": tmp_path / "tools/tool.json",
        }


def execute(args, mode="optimize", **extra):
    plan = controller.run(mode, **args, **extra)
    assert plan["status"] == "preview", plan
    assert not Path(plan["details"]).exists()
    return controller.run(
        mode, **args, **extra, execute=True, approve=plan["approval_sha256"]
    )


def test_measured_feedback_passes_and_stops(args):
    result = execute(args)
    assert (
        result["aspect_check"]["strict_pass"] and result["aspect_check"]["delta"] == 0
    )
    assert result["status"] == "passed", result
    assert result["rounds_used"] == 2 and not result["solver_started"]
    assert result["baseline"]["min_face_weight"] == pytest.approx(1 / 3.6, abs=1e-6)
    assert (
        result["final"]["min_face_weight"] >= 0.35
        and result["final"]["min_volume_ratio"] >= 0.5
    )
    assert result["final"]["cells"] == 384
    assert [result["grading"][k] for k in (1, 4, 7)] == [1, 1, 1]
    assert not (Path(result["details"]) / "round-03").exists()
    assert controller.run("optimize", **args)["status"] == "invalid"


@pytest.mark.parametrize(
    ("value", "delta", "expected", "near"),
    [
        ("5.60000000000036", 3.6e-13, "needs_decision", True),
        ("5.60000000000000001", 1e-17, "needs_decision", True),
        ("5.6000005", 5e-7, "needs_decision", False),
        ("5.59999999999984", -1.6e-13, "passed", False),
    ],
)
def test_raw_aspect_never_relaxed(args, monkeypatch, value, delta, expected, near):
    fake = native.generate

    def fixture(folder, *params):
        output = fake(folder, *params)
        if folder.name == "round-02":
            for name in ("standard.log", "extended.log"):
                path = folder / name
                path.write_text(
                    path.read_text(encoding="ascii").replace(
                        "aspect ratio = 5.6", "aspect ratio = " + value
                    ),
                    encoding="ascii",
                )
        return output

    monkeypatch.setattr(native, "generate", fixture)
    preview = controller.run("optimize", **args)
    assert preview["plan"]["aspect_policy"]["tolerance"] == 0
    result = execute(args)
    assert result["status"] == expected
    check = result["aspect_check"]
    assert check["strict_pass"] == (delta <= 0) and check["near_rounding"] == near
    assert check["baseline_raw"] == "5.6" and check["current_raw"] == value
    assert check["delta"] == delta and float(check["delta_decimal"]) == delta
    assert bool(check["hint"]) == near
    assert (
        result["final"]["min_face_weight"] >= 0.35
        and result["final"]["min_volume_ratio"] >= 0.5
    )
    assert (
        json.loads((Path(result["round_dir"]) / "record.json").read_bytes())[
            "aspect_check"
        ]
        == check
    )


@pytest.mark.parametrize("manual", [True, False])
def test_once_reuses_budget_and_same_evidence(args, manual):
    first = execute(args, "once")
    assert first["status"] == "continue", first
    initial = {
        **args,
        "previous": first["details"],
        "execute": True,
        "approve": first["approval_sha256"],
    }
    for changes in (
        {"max_cells": 500},
        {"wall_seconds": 59},
        {"grading": [1] * 8},
        {"grading": [1.1] * 8},
    ):
        assert controller.run("once", **{**initial, **changes})["status"] == "invalid"
    if manual:
        b = geometry.read_block(args["dictionary"])
        initial["grading"] = geometry.suggest(b, geometry.lines(b, [1] * 8), [1] * 8)
    second = controller.run("once", **initial)
    assert second["status"] == "passed" and second["rounds_used"] == 2, second
    assert controller.run("once", **initial)["status"] == "invalid"


def test_limits_and_incomplete_history(args):
    assert controller.run("optimize", **args, max_cells=383)["status"] == "invalid"
    assert (
        controller.run("once", **args, execute=True, approve="0" * 64)["status"]
        == "invalid"
    )
    assert controller.run("once", **args, grading=[1] * 8)["status"] == "invalid"
    result = execute(args, max_rounds=1)
    assert result["status"] == "budget_exhausted" and result["rounds_used"] == 1


def test_stale_or_edited_logs_cannot_continue(args):
    r = execute(args, "once")
    (Path(r["round_dir"]) / "extended.log").write_text(
        "Mesh OK.\nEnd\n", encoding="ascii"
    )
    after = controller.run(
        "once",
        **args,
        previous=r["details"],
        execute=True,
        approve=r["approval_sha256"],
    )
    assert (
        after["status"] == "invalid" and not (Path(r["details"]) / "round-02").exists()
    )


@pytest.mark.parametrize(
    ("source", "replacement"),
    [
        ("edges ();", "edges (); libs (foo);"),
        ("scale 0.001;", "#include file"),
        ("3.6 3 1", "3.6 4 1"),
        ("0 3 2 1", "0 1 2 3"),
        ("type wall", "type coded"),
        ("(8.2 0 0)", "(8.3 0 0)"),
        ("3.6 3 1", "3.6 3 $foo"),
    ],
)
def test_strict_input(args, source, replacement):
    args["dictionary"].write_text(BLOCK.replace(source, replacement), encoding="ascii")
    assert controller.run("once", **args)["status"] == "invalid"


def test_timeout_cancel_and_incomplete_quality(args, monkeypatch):
    def fail(*_):
        raise TimeoutError("timed out")

    monkeypatch.setattr(native, "generate", fail)
    result = execute(args)
    assert (
        result["status"] == "budget_exhausted"
        and Path(result["details"], "terminal.json").is_file()
    )
    with pytest.raises(ValueError):
        quality._check("Mesh OK.\nEnd", True)


def test_corrupt_coordinate_and_log(args, tmp_path):
    b = geometry.read_block(args["dictionary"])
    folder = tmp_path / "fixture"
    fixture_grid(folder, b, [1] * 8)
    points = folder / "case/constant/polyMesh/points"
    points.write_text(
        points.read_text().replace("(0 0 0)", "(0 0 0.0001)"), encoding="ascii"
    )
    with pytest.raises(ValueError):
        quality.audit(folder, b, [1] * 8)
    log = folder / "extended.log"
    log.write_text("Failed 2 mesh checks.\nMesh OK.\nEnd\n", encoding="ascii")
    with pytest.raises(ValueError):
        quality._log(log)


def test_cli_preview_no_side_effects(args, capsys):
    code = controller.main(
        [
            "once",
            "--dict",
            str(args["dictionary"]),
            "--tool-json",
            str(args["tool_json"]),
            "--project",
            str(args["project"]),
        ]
    )
    assert code == 0 and json.loads(capsys.readouterr().out)["status"] == "preview"
    assert not args["project"].exists()


def test_no_changes_after_initial_pass(args):
    balanced = (
        BLOCK.replace("8.2", "7.0")
        .replace("8.8", "7.0")
        .replace("3.6 3", "3 3")
        .replace("3.9 3", "3 3")
        .replace("(1 2 1)", "(1.5 2 1)")
        .replace("7.0", "7.5")
        .replace("8.4 3", "4.5 3")
        .replace("12)", "7.5)")
    )
    args["dictionary"].write_text(balanced, encoding="ascii")
    result = execute(args)
    assert result["status"] == "passed" and result["rounds_used"] == 1, result


def test_elapsed_time_cannot_be_reset_between_atomic_calls(args, monkeypatch):
    first = execute(args, "once")
    now = controller.time.monotonic()
    monkeypatch.setattr(controller.time, "monotonic", lambda: now + 601)
    result = controller.run(
        "once",
        **args,
        previous=first["details"],
        execute=True,
        approve=first["approval_sha256"],
    )
    assert result["status"] == "budget_exhausted"
    assert not (Path(first["details"]) / "round-02").exists()


@pytest.mark.parametrize("outcome", ["cancelled", "timeout", "ok"])
def test_owned_process_cleanup_before_return(tmp_path, monkeypatch, outcome):
    events = []

    class Owner:
        name = "synthetic"
        scratch = tmp_path

        def __init__(self, resources, task):
            assert resources["cores"] == 1 and resources["memory_bytes"] == 4 * 1024**3

        def spawn_options(self):
            return {"creationflags": 4}

        def attach_and_resume(self, process):
            events.append("attach")

        def terminate(self, process):
            events.append("terminate")
            process.exited = True

        def wait_empty(self, process):
            events.append("empty")

        def observation(self):
            return {}

        def close(self):
            events.append("close")

    class Fake:
        pid = 123
        exited = False

        def __init__(self, command, **kw):
            assert kw["creationflags"] & 4 and not kw["shell"]

        def wait(self, timeout):
            if self.exited:
                return 0
            if outcome == "cancelled":
                raise KeyboardInterrupt
            if outcome == "timeout":
                raise native.subprocess.TimeoutExpired("test", 10)
            return 0

        def poll(self):
            return 0 if self.exited else None

    monkeypatch.setattr(native, "ResourceOwner", Owner)
    monkeypatch.setattr(native.subprocess, "Popen", Fake)
    monkeypatch.setattr(native.subprocess, "CREATE_NO_WINDOW", 0, raising=False)

    def invoke():
        native._launch(
            tmp_path, "synthetic", ["checkMesh"], {}, native.time.monotonic() + 30
        )

    if outcome == "ok":
        invoke()
    else:
        with pytest.raises(
            KeyboardInterrupt if outcome == "cancelled" else TimeoutError
        ):
            invoke()
    assert events == ["attach", "terminate", "empty", "close"]
