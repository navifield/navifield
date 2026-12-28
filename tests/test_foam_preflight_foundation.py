"""Synthetic pressure-driven cases only. No external input or solver required."""

import pytest

from navifield import preflight


def _file(name, body, cls="dictionary"):
    return f"FoamFile {{ version 2.0; class {cls}; object {name}; format ascii; }}\n{body}\n"


@pytest.fixture
def files():
    result = {
        "constant/physicalProperties": _file(
            "physicalProperties",
            "viscosityModel constant; nu [0 2 -1 0 0 0 0] 8.97e-6;",
        ),
        "constant/momentumTransport": _file(
            "momentumTransport",
            "simulationType RAS; RAS { model kOmegaSST; turbulence true; printCoeffs no; }",
        ),
        "system/fvSchemes": _file(
            "fvSchemes",
            """ddtSchemes {default steadyState;}
            gradSchemes {default Gauss linear;}
            divSchemes {
              default none;
              div(phi,U) bounded Gauss upwind;
              div(phi,k) Gauss upwind;
              div(phi,omega) bounded Gauss upwind;
              div((nuEff*dev2(T(grad(U))))) Gauss linear;
            }
            laplacianSchemes { default Gauss linear limited 0.55; }
            interpolationSchemes { default linear; }
            snGradSchemes { default limited 0.35; }
            wallDist { method meshWave; }""",
        ),
        "system/fvSolution": _file(
            "fvSolution",
            """solvers {
              p { solver GAMG; tolerance 4e-8; relTol 0.1; smoother GaussSeidel; }
              "(U|omega|k)" {solver smoothSolver; tolerance 5e-10; relTol 0; smoother symGaussSeidel;}
            }
            SIMPLE {
              nNonOrthogonalCorrectors 3; consistent yes;
              residualControl {p 1e-5; U 3e-5; "(k|omega)" 2e-5;}
            }
            relaxationFactors {fields { p 0.5; } equations { U 0.6; k 0.8; omega 0.7; }}
            cache { grad(U); }""",
        ),
        "constant/polyMesh/boundary": _file(
            "boundary",
            """3
            (
            solidWall {type wall; inGroups List<word> 1(wall); nFaces 2; startFace 0;}
            portA {type patch; nFaces 1; startFace 2;}
            portB {type patch; nFaces 1; startFace 3;}
            )""",
            "polyBoundaryMesh",
        ),
    }
    profiles = {
        "U": ("0 1 -1 0 0 0 0", "(0 0 0)", "pressureInletOutletVelocity", "noSlip"),
        "p": ("0 2 -2 0 0 0 0", "-0.625", "fixedValue", "zeroGradient"),
        "k": ("0 2 -2 0 0 0 0", "1e-3", "inletOutlet", "kqRWallFunction"),
        "omega": ("0 0 -1 0 0 0 0", "37", "inletOutlet", "omegaWallFunction"),
        "nut": ("0 2 -1 0 0 0 0", "0", "calculated", "nutkWallFunction"),
    }
    for name, (dim, value, opening, wall) in profiles.items():
        inlet = f"inletValue uniform {value};" if opening == "inletOutlet" else ""
        wallvalue = "" if name in ("U", "p") else f"value uniform {value};"
        other = "1.53e-2" if name == "p" else value
        result["0/" + name] = _file(
            name,
            f"""/* generated */ dimensions [{dim}]; internalField uniform {value};
            boundaryField {{
               portA {{type {opening}; {inlet} value uniform {value};}}
               portB {{type {opening}; {inlet} value uniform {other};}}
               solidWall {{type {wall}; {wallvalue}}}
            }}""",
            "volVectorField" if name == "U" else "volScalarField",
        )
    return result


def test_foundation_planning_and_ambiguous_module(files, tmp_path):
    files["system/controlDict"] = (
        "application foamRun; solver incompressibleFluid; startTime 0; deltaT 1;"
    )
    for name, kind, body in (
        ("points", "vectorField", "4((0 0 0) (1 0 0) (0 1 0) (0 0 1))"),
        ("faces", "faceList", "4(3(0 2 1) 3(0 1 3) 3(0 3 2) 3(1 2 3))"),
        ("owner", "labelList", "4(0 0 0 0)"),
        ("neighbour", "labelList", "0()"),
    ):
        files["constant/polyMesh/" + name] = _file(name, body, kind)
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="ascii")
    answer = preflight.inspect_case(tmp_path)
    assert answer["application"] == "foamRun"
    assert answer["solver"] == "incompressibleFluid"
    assert answer["planned_applications"] == ["simpleFoam", "pimpleFoam"]
    path = tmp_path / "system/controlDict"
    path.write_text(files["system/controlDict"] + " solver other;", encoding="ascii")
    assert preflight.inspect_case(tmp_path)["status"] == "read_only"
