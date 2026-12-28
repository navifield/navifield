"""Synthetic decks only. No native program, network connection or GUI is needed."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from navifield import preflight as pre

_FLOW = "0 1 -1 0 0 0 0"
_KINEMATIC = "0 2 -2 0 0 0 0"
_FACES = ("feed", "drain", "skin")


def _put(root, path, content):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content.encode("ascii") if isinstance(content, str) else content)
    return file


def _field(name, dims, value, conditions, faces=_FACES, binary=False):
    kind = {
        "U": "volVectorField",
        "phi": "surfaceScalarField",
        "pointDisplacement": "pointVectorField",
    }.get(name, "volScalarField")
    fmt = 'binary; arch "LSB;label=32;scalar=64"' if binary else "ascii"
    header = f"FoamFile {{ version 2.0; format {fmt}; class {kind}; object {name}; }}\n"
    patch = "\n".join(
        f"{key} {{ type {bc}; }}" for key, bc in zip(faces, conditions, strict=True)
    )
    return (
        header
        + f"dimensions [{dims}];\ninternalField {value};\nboundaryField\n{{\n{patch}\n}}\n"
    ).encode("ascii")


def _source(path, faces=_FACES, binary=False, gas=False):
    for name, kind, body in (
        ("points", "vectorField", "4((0 0 0) (1 0 0) (0 1 0) (0 0 1))"),
        ("faces", "faceList", "4(3(0 2 1) 3(0 1 3) 3(0 3 2) 3(1 2 3))"),
        ("owner", "labelList", "4(0 0 0 0)"),
        ("neighbour", "labelList", "0()"),
        (
            "boundary",
            "polyBoundaryMesh",
            f"""3
(
{faces[0]} {{ type patch; nFaces 1; startFace 0; }}
{faces[1]} {{ type patch; nFaces 1; startFace 1; }}
{faces[2]} {{ type wall; nFaces 2; startFace 2; }}
)""",
        ),
    ):
        _put(
            path,
            "constant/polyMesh/" + name,
            f"FoamFile {{ format ascii; class {kind}; object {name}; }}\n{body}\n",
        )

    def dictionary(name, body):
        _put(
            path,
            name,
            f"FoamFile {{ format ascii; class dictionary; object {name.split('/')[-1]}; }}\n"
            + body
            + "\n",
        )

    app = "rhoPimpleFoam" if gas else "simpleFoam"
    dictionary(
        "system/controlDict",
        f"""application {app};
startFrom startTime;
startTime 0;
endTime 3;
deltaT 0.001;
functions {{ discardedMonitor {{ type writeCellCentres; }} }}""",
    )
    dictionary(
        "system/fvSolution",
        "PIMPLE { nCorrectors 2; }"
        if gas
        else "SIMPLE { nNonOrthogonalCorrectors 0; }",
    )
    dictionary(
        "system/fvSchemes",
        "ddtSchemes { default " + ("Euler" if gas else "steadyState") + "; }",
    )
    dictionary("constant/turbulenceProperties", "simulationType laminar;")
    if gas:
        dictionary(
            "constant/thermophysicalProperties",
            "thermoType { equationOfState perfectGas; }",
        )
        _put(
            path,
            "0/T",
            _field(
                "T",
                "0 0 0 1 0 0 0",
                "uniform 295",
                (
                    "totalTemperature; T0 uniform 300; value uniform 300",
                    "zeroGradient",
                    "zeroGradient",
                ),
                faces,
            ),
        )
        _put(
            path,
            "0/alphat",
            _field(
                "alphat",
                "1 -1 -1 0 0 0 0",
                "uniform 0",
                ["calculated; value uniform 0"] * 3,
                faces,
            ),
        )
    else:
        dictionary(
            "constant/transportProperties",
            "transportModel Newtonian;\nnu [0 2 -1 0 0 0 0] 1e-6;",
        )
    u = _field(
        "U",
        _FLOW,
        "nonuniform List<vector> 1(@)",
        ("fixedValue; value uniform (0 0 1)", "zeroGradient", "noSlip"),
        faces,
        binary,
    )
    p = _field(
        "p",
        "1 -1 -2 0 0 0 0" if gas else _KINEMATIC,
        "nonuniform List<scalar> 1(@)",
        ("zeroGradient", "fixedValue; value uniform 1", "zeroGradient"),
        faces,
        binary,
    )
    _put(
        path,
        "0/U",
        u.replace(
            b"@", struct.pack("<3d", 0.1, 0.2, 0.3) if binary else b"(0.1 0.2 0.3)"
        ),
    )
    _put(path, "0/p", p.replace(b"@", struct.pack("<d", 1.125) if binary else b"1.125"))
    _put(path, "99/U", b"old result must never be copied")
    _put(path, "postProcessing/history.dat", b"old monitor")
    _put(path, "Allrun", b"not an input")
    return path


def _invoke(capsys, *args, code=0):
    assert pre.main(list(map(str, args))) == code
    response = json.loads(capsys.readouterr().out)
    assert response["solver_started"] is False
    return response


def _snapshot(root):
    return {
        f.relative_to(root): (f.read_bytes(), f.stat().st_mtime_ns)
        for f in root.rglob("*")
        if f.is_file()
    }


def test_scan_matches_planner_and_keeps_input_immutable(tmp_path, capsys):
    accepted = _source(tmp_path / "汉字 1" / "internal", binary=True)
    rejected = _source(tmp_path / "汉字 2")
    _put(rejected, "0/nut", "boundaryField { solid { type otherWall; } }")
    control = rejected / "system/controlDict"
    control.write_text(control.read_text() + "\n// libs (ignored);\n")
    before = _snapshot(tmp_path)
    result = _invoke(capsys, "--scan", tmp_path)
    assert result["counts"] == {"read_only": 1, "plannable": 1}
    good, bad = result["cases"]
    assert Path(good["path"]) == accepted.resolve()
    assert good["application"] == "simpleFoam"
    assert good["planned_applications"] == ["simpleFoam", "pimpleFoam"]
    assert bad["status"] == "read_only"
    assert "边界" in bad["reason"]
    assert bad["unsupported_boundaries"] == [{"file": "0/nut", "type": "otherWall"}]
    assert bad["libraries"] == []
    assert _snapshot(tmp_path) == before


def test_literal_module_libraries_and_extra_sources(tmp_path, capsys):
    root = _source(tmp_path / "plugin")
    _put(
        root,
        "system/controlDict",
        """
        solver myInterface;
        libs ("libAlpha.so" libBeta.so);
        // application simpleFoam;
        functions { dump { solver nested; } }
    """,
    )
    _put(root, "constant/fvModels", "porous { type inertial; }")
    _put(root, "constant/dynamicMeshDict", 'motionSolverLibs ("motion.so");')
    _put(root, "system/functions", 'writer { libs ("post.so"); }')
    _put(root, "0/phase1", "boundaryField { in { type customFeed; libs (feed.so); } }")
    case = _invoke(capsys, root)["cases"][0]
    assert case["status"] == "read_only"
    assert case["application"] is None
    assert case["solver"] == "myInterface"
    assert case["extra_sources"] == ["constant/fvModels"]
    assert case["libraries"] == [
        "feed.so",
        "libAlpha.so",
        "libBeta.so",
        "motion.so",
        "post.so",
    ]
    assert case["library_files"]["system/functions"] == ["post.so"]
    assert case["library_files"]["0/phase1"] == ["feed.so"]
    assert case["unsupported_boundaries"] == [
        {"file": "0/phase1", "type": "customFeed"}
    ]


def test_bad_and_unsupported_inputs_do_not_hide_other_cases(tmp_path, capsys):
    good = _source(tmp_path / "supported")
    directive = _source(tmp_path / "directive")
    _put(directive, "system/controlDict", '#include "other"\napplication simpleFoam;')
    unsupported = _source(tmp_path / "unseen")
    _put(unsupported, "system/controlDict", "application unknownApp;")
    result = _invoke(capsys, tmp_path / "missing", directive, unsupported, good, code=2)
    assert [row["status"] for row in result["cases"]] == [
        "error",
        "read_only",
        "read_only",
        "plannable",
    ]
    assert result["cases"][2]["application"] == "unknownApp"
    assert result["cases"][2]["reason"] == "当前应用不在已核验执行范围"


def test_hard_links_rejected_before_planning(tmp_path, monkeypatch, capsys):
    root = _source(tmp_path / "input")
    os.link(root / "0/U", tmp_path / "linked")
    monkeypatch.setattr(
        pre.deck, "plan", lambda *_: pytest.fail("unsafe case reached planner")
    )
    assert "硬链接" in _invoke(capsys, root, code=2)["cases"][0]["reason"]


def test_directory_reparse_is_rejected(tmp_path, monkeypatch, capsys):
    root = _source(tmp_path / "input")
    original = pre._is_link_or_reparse
    monkeypatch.setattr(
        pre, "_is_link_or_reparse", lambda f: f == root / "system" or original(f)
    )
    monkeypatch.setattr(
        pre.deck, "plan", lambda *_: pytest.fail("unsafe case reached planner")
    )
    for args in [(root,), ("--scan", tmp_path)]:
        assert _invoke(capsys, *args, code=2)["counts"] == {"error": 1}


def test_reject_parent_jump_and_empty_batch(tmp_path, capsys):
    root = _source(tmp_path / "case")
    _invoke(capsys, root / ".." / "case", code=2)
    empty = tmp_path / "empty"
    empty.mkdir()
    _invoke(capsys, "--scan", empty, code=2)


def test_unc_is_rejected_without_inspecting_remote_files(monkeypatch, capsys):
    monkeypatch.setattr(
        pre, "_is_link_or_reparse", lambda *_: pytest.fail("probed remote path")
    )
    _invoke(capsys, "--scan", "//example.invalid/share/input", code=2)


def test_linked_ancestor_reports_local_copy_required(tmp_path, monkeypatch, capsys):
    root = _source(tmp_path / "parent" / "input")
    original = pre._is_link_or_reparse
    monkeypatch.setattr(
        pre, "_is_link_or_reparse", lambda f: f == root.parent or original(f)
    )
    case = _invoke(capsys, root, code=2)["cases"][0]
    assert "实体目录" in case["reason"]


def test_reject_mixed_case_hardlink_inside_input(tmp_path, capsys):
    root = _source(tmp_path / "input")
    linked = root / "system" / "controlDict"
    os.link(linked, tmp_path / "linked")
    if os.name == "nt":
        (root / "system").rename(root / "TEMP-system")
        (root / "TEMP-system").rename(root / "SYSTEM")
    case = _invoke(capsys, root, code=2)["cases"][0]
    assert "硬链接" in case["reason"]


def test_module_cli_from_another_directory(tmp_path):
    root = _source(tmp_path / "输入 one")
    source = Path(pre.__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            "-S",
            "-B",
            "-X",
            "utf8",
            "-m",
            "navifield.preflight",
            root,
        ],
        env={**os.environ, "PYTHONPATH": str(source)},
        cwd=tmp_path,
        capture_output=True,
        encoding="utf8",
        timeout=30,
        check=True,
    )
    parsed = json.loads(result.stdout)
    assert parsed["counts"] == {"plannable": 1}
    assert parsed["cases"][0]["path"] == str(root)


def test_collect_matches_cli_with_standard_monitors_and_no_stdout(tmp_path, capsys):
    """Known field monitors can be recorded; an additional library blocks planning."""
    root = _source(tmp_path / "monitor")
    control = root / "system/controlDict"
    control.write_text(
        """application simpleFoam; startTime 0; deltaT 1;
        functions {
            report { type surfaceFieldValue; libs (fieldFunctionObjects); }
            cells { type writeCellVolumes; libs ("fieldFunctionObjects"); }
        }
        """,
        encoding="ascii",
    )
    before = _snapshot(root)
    result = pre.collect([tmp_path], scan=True)
    assert capsys.readouterr().out == ""
    assert result["schema"] == "navifield.preflight/1"
    assert result["counts"] == {"plannable": 1}
    assert result == _invoke(capsys, "--scan", tmp_path)
    assert _snapshot(root) == before
    with control.open("a", encoding="ascii") as stream:
        stream.write('\nlibs ("libUnverified.so");')
    blocked = pre.inspect_case(root)
    assert blocked["status"] == "read_only"
    assert "planned_applications" not in blocked
    assert blocked["library_files"] == {
        "system/controlDict": ["fieldFunctionObjects", "libUnverified.so"]
    }


@pytest.mark.parametrize(
    "line",
    [
        'libs ("libCustom.so");',
        'libs ("fieldFunctionObjects");',
        'libs ("fieldFunctionObjects" "libOther.so");',
        "functions { user { type unknown; libs (fieldFunctionObjects); } }",
        'functions { user { type writeCellCentres; libs ("/tmp/fieldFunctionObjects"); } }',
        'motionSolverLibs ("libfvMotionSolvers.dll");',
        'libs ("libBroken.so"); libs (',
        'libs "libIncomplete.so";',
        'libs ("unmatched);',
        'libs (""""");',
    ],
)
def test_unverified_and_malformed_libraries_block_planning(tmp_path, line):
    root = _source(tmp_path / "library")
    _put(
        root,
        "system/controlDict",
        "application simpleFoam; startTime 0; deltaT 1;\n" + line,
    )
    case = pre.inspect_case(root)
    assert case["status"] == "read_only"
    assert case.get("library_files") or case.get("unreadable_metadata")
    assert "planned_applications" not in case


@pytest.mark.parametrize(
    "name, body, item",
    [
        ("constant/fvOptions", "source { type unknown; }", "extra_sources"),
        ("system/fvConstraints", "input { type unknown; }", "extra_sources"),
        ("constant/radiationProperties", "radiation on;", "extra_sources"),
        ("system/fvSolution", "SIMPLE {} libs (libOther.so);", "library_files"),
        ("0/p", b"FoamFile { format binary; }\x81\xff", "unreadable_metadata"),
        ("system/controlDict", b"\x81\xff", "unreadable_metadata"),
    ],
)
def test_incomplete_or_unsupported_metadata_never_planned(tmp_path, name, body, item):
    root = _source(tmp_path / "missing-metadata")
    _put(root, name, body)
    case = pre.inspect_case(root)
    assert case["status"] == "read_only"
    assert name in case[item]


def test_gas_thermodynamics_and_pressure_rejections(tmp_path):
    root = _source(tmp_path / "gas", gas=True)
    assert pre.inspect_case(root)["planned_applications"] == ["rhoPimpleFoam"]
    p = root / "0/p"
    p.write_bytes(p.read_bytes().replace(b"value uniform 1", b"value uniform -1"))
    assert pre.inspect_case(root)["status"] == "read_only"
    _put(
        root,
        "constant/thermophysicalProperties",
        "thermoType { equationOfState other; }",
    )
    assert "理想气体" in pre.inspect_case(root)["reason"]


@pytest.mark.parametrize(
    "name, old, new",
    [
        ("0/U", _FLOW, "1 0 0 0 0 0 0"),
        ("0/p", "fixedValue; value uniform 1", "zeroGradient"),
        ("0/p", "fixedValue; value uniform 1", "fixedValue"),
        ("constant/transportProperties", "1e-6", "-1e-6"),
        ("constant/polyMesh/boundary", "startFace 2", "startFace 0"),
        ("system/fvSolution", "SIMPLE", "PIMPLE"),
        ("system/controlDict", "deltaT 0.001", "deltaT nan"),
        ("system/controlDict", "startTime 0;", "startTime 0; startFrom latestTime;"),
        ("system/fvSchemes", "steadyState", "Euler"),
        ("constant/polyMesh/owner", "format ascii", "format binary"),
    ],
)
def test_reject_inconsistent_physical_metadata(tmp_path, name, old, new):
    root = _source(tmp_path / "inconsistent")
    file = root / name
    data = file.read_text(encoding="ascii")
    assert old in data
    file.write_text(data.replace(old, new, 1), encoding="ascii")
    assert pre.inspect_case(root)["status"] == "read_only"
