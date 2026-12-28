import pytest

from navifield.foam_counts import inventory


def field(name, kind, body):
    return f"FoamFile {{ format ascii; class {kind}; object {name}; }}\n{body}"


def case(tmp_path):
    p = tmp_path / "constant/polyMesh"
    p.mkdir(parents=True)
    for name, kind, body in [
        ("boundary", "polyBoundaryMesh", "1(w { type wall; startFace 1; nFaces 6; })"),
        ("points", "vectorField", "5("),
        ("faces", "faceList", "7("),
        ("owner", "labelList", "7(0 0 0 0 1 1 1)"),
        ("neighbour", "labelList", "1(1)"),
    ]:
        (p / name).write_text(field(name, kind, body))
    return p


def test_separate_sources(tmp_path):
    case(tmp_path)
    s = tmp_path / "system"
    s.mkdir()
    block = "hex (0 1 2 3 4 5 6 7) (12 3 6) simpleGrading (1 1 1)"
    file = s / "blockMeshDict"
    body = f"blocks ({block} {block});"
    file.write_text(field(file.name, "dictionary", body))
    row = inventory(tmp_path)
    assert not row["quality_verified"]
    first, second = row["records"]
    assert first["point_face_headers_only"] and first["cells"] == 2
    assert second["estimated_cells"] == 432
    file.write_text(field(file.name, "dictionary", "unrelated {" + body + "}"))
    assert "error" in inventory(tmp_path)["records"][1]


@pytest.mark.parametrize(
    "name,kind,body",
    [
        ("points", "vectorField", "0("),
        ("faces", "volScalarField", "7("),
        ("owner", "labelList", "7(0 0 1)"),
        ("neighbour", "labelList", "1(-1)"),
        ("neighbour", "labelList", "1(0)"),
        ("neighbour", "labelList", "1(4)"),
    ],
)
def test_refuse_bad_sources(tmp_path, name, kind, body):
    p = case(tmp_path)
    (p / name).write_text(field(name, kind, body))
    assert "error" in inventory(tmp_path)["records"][0]
