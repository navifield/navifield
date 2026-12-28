"""Only generated, non-executed input. No native tools or customer files."""

import pytest

from navifield import preflight
from navifield.foam_velocity import validated_velocity


def _put(root, name, data):
    f = root / name
    f.parent.mkdir(exist_ok=True, parents=True)
    f.write_bytes(data.encode("ascii") if isinstance(data, str) else data)


def _file(name, kind, body):
    return f"FoamFile {{version 2.0; format ascii; class {kind}; object {name};}}\n{body}\n"


def _field(name, dims, inside, bc):
    kind = {
        "U": "volVectorField",
        "pointDisplacement": "pointVectorField",
        "travel": "pointVectorField",
    }.get(name, "volScalarField")
    desc = "".join(
        f"{patch} {{ type {condition}; }}\n"
        for patch, condition in zip(("from_A", "to_B", "panel"), bc, strict=True)
    )
    return _file(
        name,
        kind,
        f"dimensions [{dims} 0 0 0];\ninternalField uniform {inside};\nboundaryField {{\n{desc}}}",
    )


@pytest.fixture
def trial(tmp_path):
    root = tmp_path / "generated"
    data = {}
    for name, kind, body in [
        (
            "boundary",
            "polyBoundaryMesh",
            "3 (from_A {type patch; nFaces 1; startFace 1;} to_B {type patch; nFaces 1; startFace 2;} panel {type wall; nFaces 4; startFace 3;})",
        ),
        ("owner", "labelList", "7 (0 0 0 0 1 1 1)"),
        ("neighbour", "labelList", "1 (1)"),
        ("points", "vectorField", "5 ((0 0 0)(1 0 0)(0 1 0)(0 0 1)(0 0 -1))"),
        (
            "faces",
            "faceList",
            "7 (3(0 2 1) 3(0 1 3) 3(1 2 3) 3(2 0 3) 3(0 4 1) 3(1 4 2) 3(2 4 0))",
        ),
        ("cellZones", "regIOobject", "0()"),
        ("faceZones", "regIOobject", "0()"),
    ]:
        data["constant/polyMesh/" + name] = _file(name, kind, body)
    for name, body in {
        "system/controlDict": "application rhoPimpleFoam; startFrom startTime; startTime 0; endTime 1; deltaT 0.01; stopAt endTime;",
        "system/fvSolution": "PIMPLE { nCorrectors 2; }",
        "system/fvSchemes": "ddtSchemes {default Euler;}",
        "constant/turbulenceProperties": "simulationType RAS; RAS { RASModel kOmegaSST; turbulence on; }",
        "constant/thermophysicalProperties": "thermoType { equationOfState perfectGas; }",
        "constant/dynamicMeshDict": 'dynamicFvMesh dynamicMotionSolverFvMesh; motionSolverLibs ("libfvMotionSolvers.dll"); solver displacementLayeredMotion;',
    }.items():
        data[name] = _file(name.split("/")[-1], "dictionary", body)
    expr = 'exprFixedValue; evaluateOnConstruction false; variables ("scale=0.04;"); valueExpr "normal()*weightAverage(T)*p*scale"; value uniform (0 0 0)'
    data["0/U"] = _field(
        "U",
        "0 1 -1 0",
        "(0 0 0)",
        (
            expr,
            "pressureInletOutletVelocity; value uniform (0 0 0)",
            "movingWallVelocity; value uniform (0 0 0)",
        ),
    )
    data["0/p"] = _field(
        "p",
        "1 -1 -2 0",
        "100000",
        ("zeroGradient", "fixedValue; value uniform 100000", "zeroGradient"),
    )
    data["0/T"] = _field(
        "T", "0 0 0 1", "300", ("zeroGradient", "zeroGradient", "zeroGradient")
    )
    for n, dim in [
        ("k", "0 2 -2 0"),
        ("omega", "0 0 -1 0"),
        ("nut", "0 2 -1 0"),
        ("alphat", "1 -1 -1 0"),
    ]:
        data["0/" + n] = _field(n, dim, "1", ["calculated; value uniform 1"] * 3)
    data["0/pointDisplacement"] = _field(
        "pointDisplacement",
        "0 1 0 0",
        "(0 0 0)",
        (
            "calculated",
            "calculated",
            "uniformInterpolatedDisplacement; field travel; interpolationScheme linear; value uniform (0 0 0)",
        ),
    )
    for t in ("0", "0.5", "1"):
        data[t + "/travel"] = _field("travel", "0 1 0 0", "(0 0 0)", ["calculated"] * 3)
    raw = {k: v.encode("ascii") for k, v in data.items()}
    for name, v in raw.items():
        _put(root, name, v)
    return root, raw


def test_candidate_preserves_original_velocity_and_all_drivers(trial):
    root, raw = trial
    before = raw.copy()
    assert validated_velocity(root, raw) == raw["0/U"].decode("ascii")
    assert validated_velocity(root, raw["0/U"]) == raw["0/U"].decode("ascii")
    assert raw == before
    assert all((root / k).read_bytes() == v for k, v in before.items())


@pytest.mark.parametrize(
    "name,old,new",
    [
        ("0/U", "normal()", "external()"),
        ("0/U", "normal()", "normal()/* hidden */"),
        ("0/U", "scale=0.04;", "scale=$value;"),
        ("0/U", "scale=0.04;", "scale=#eval;"),
        ("0/U", "evaluateOnConstruction false", "evaluateOnConstruction true"),
        ("0/U", "movingWallVelocity;", "movingWallVelocity; libs (external);"),
        ("0/U", "movingWallVelocity;", "movingWallVelocity; unrelated 2;"),
        ("0/U", "weightAverage(T)", "unknown"),
        ("0/U", "weightAverage(T)", "1"),
        ("0/T", "uniform 300;", "uniform -1;"),
        ("0/p", "zeroGradient", "fixedValue; value uniform 1"),
        ("0/pointDisplacement", "linear", "other"),
        ("0.5/travel", "internalField", "notAField"),
        ("0.5/travel", "(0 0 0)", "(0 0 nan)"),
        ("0.5/travel", "calculated;", "calculated; codeStream other;"),
        ("system/controlDict", "startFrom startTime", "startFrom latestTime"),
        ("system/controlDict", "endTime 1;", "endTime 2;"),
        (
            "system/controlDict",
            "application rhoPimpleFoam;",
            "application rhoPimpleFoam; #include extra",
        ),
    ],
)
def test_guard_fails_closed(trial, name, old, new):
    root, raw = trial
    assert old.encode() in raw[name]
    raw[name] = raw[name].replace(old.encode(), new.encode(), 1)
    _put(root, name, raw[name])
    with pytest.raises(ValueError):
        validated_velocity(root, raw)


def test_edited_copy_mismatch_and_missing_middle_frame(trial):
    root, raw = trial
    changed = {**raw, "0/T": raw["0/T"] + b" "}
    with pytest.raises(ValueError):
        validated_velocity(root, changed)
    # Irregular cadence also catches an isolated missing frame with both endpoints present.
    _put(root, "0.25/travel", raw["0.5/travel"])
    with pytest.raises(ValueError):
        validated_velocity(root, raw)


def test_validated_motion_dictionary_is_scoped_to_its_solver(trial):
    root, raw = trial
    approved = preflight.inspect_case(root)
    assert approved["status"] == "plannable", approved
    assert approved["planned_applications"] == ["rhoPimpleFoam"]
    path = "constant/dynamicMeshDict"
    _put(root, path, raw[path].replace(b"libfvMotionSolvers.dll", b"external.dll"))
    assert preflight.inspect_case(root)["status"] == "read_only"
