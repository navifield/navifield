"""Synthetic two-cell surface fields only. No external cases or solver."""

import struct

import pytest

from navifield.foam_flux import check_initial_phi


@pytest.fixture
def case(tmp_path):
    mesh = tmp_path / "constant/polyMesh"
    mesh.mkdir(parents=True)
    records = {
        "points": ("vectorField", 5, "(0 0 0) (1 0 0) (0 1 0) (0 0 1) (0 0 -1)"),
        "faces": (
            "faceList",
            7,
            "3(0 2 1) 3(0 1 3) 3(1 2 3) 3(2 0 3) 3(0 4 1) 3(1 4 2) 3(2 4 0)",
        ),
        "owner": ("labelList", 7, "0 0 0 0 1 1 1"),
        "neighbour": ("labelList", 1, "1"),
        "boundary": (
            "polyBoundaryMesh",
            3,
            """A {type patch; nFaces 1; startFace 1;}
                B {type patch; nFaces 2; startFace 2;}
                skin {type wall; nFaces 3; startFace 4;}""",
        ),
    }
    for name, (kind, n, values) in records.items():
        (mesh / name).write_bytes(
            (
                f"FoamFile {{ version 2.0; format ascii; class {kind}; object {name}; }}\n"
                f"{n}\n(\n{values}\n)\n"
            ).encode("ascii")
        )
    return tmp_path


def _field(binary=True, mass=False):
    fmt = 'binary; arch "LSB;label=32;scalar=64"' if binary else "ascii"
    dims = "1 0" if mass else "0 3"
    text = f"""FoamFile
    {{
      version 2.0; format {fmt};
      class surfaceScalarField; object phi; location "0.125";
    }}
    dimensions [{dims} -1 0 0 0 0];
    oriented true;
    internalField nonuniform List<scalar> 1(@internal);
    boundaryField
    {{
       B {{ type calculated; value nonuniform List<scalar> 2(@outgoing); }}
       skin {{ type calculated; value uniform 0; }}
       A {{ type calculated; value nonuniform List<scalar> 1(@incoming); }}
    }}
    // synthetic only
    """
    raw = text.encode()
    for label, vals in (
        (b"@internal", (0.02,)),
        (b"@outgoing", (0.01, 0.02)),
        (b"@incoming", (-0.03,)),
    ):
        block = (
            struct.pack("<" + "d" * len(vals), *vals)
            if binary
            else " ".join(map(str, vals)).encode()
        )
        raw = raw.replace(label, block)
    return raw


@pytest.mark.parametrize("binary", [True, False])
@pytest.mark.parametrize("mass", [True, False])
def test_reads_historical_location_and_original_arrays(case, binary, mass):
    data = _field(binary, mass)
    before = bytes(data)
    assert check_initial_phi(data, case, mass) == {"binary": binary, "historical": True}
    assert data == before
    with pytest.raises(ValueError):
        check_initial_phi(data, case, not mass)


def test_binary_bytes_may_contain_punctuation(case):
    data = _field().replace(struct.pack("<d", 0.02), b"#);$/*\x00\x3f", 1)
    assert check_initial_phi(data, case, False)["binary"]


def test_uniform_current_start(case):
    data = (
        _field(False)
        .replace(b'location "0.125";', b'location "0";')
        .replace(b"nonuniform List<scalar> 1(0.02)", b"uniform 0")
    )
    assert check_initial_phi(data, case, False) == {
        "binary": False,
        "historical": False,
    }


@pytest.mark.parametrize(
    "old,new",
    [
        (b"object phi;", b"object phi.old;"),
        (b"surfaceScalarField", b"volScalarField"),
        (b"scalar=64", b"scalar=32"),
        (b"LSB", b"MSB"),
        (b"oriented true", b"oriented false"),
        (b"type calculated;", b"type fixedValue;"),
        (b"value uniform 0;", b"value uniform 1;"),
        (b"B {", b"C {"),
        (b"B {", b"A {"),
        (b"2(", b"3("),
        (b"1(", b"0("),
        (b"// synthetic", b'#include "file" // synthetic'),
        (b"dimensions", b"dimensions [0 3 -1 0 0 0 0]; dimensions"),
        (struct.pack("<d", -0.03), struct.pack("<d", float("nan"))),
        (struct.pack("<d", 0.02), struct.pack("<d", 0.02)[:-1]),
    ],
)
def test_rejects_corrupt_or_unsupported_flux(case, old, new):
    data = _field()
    assert old in data
    with pytest.raises(ValueError):
        check_initial_phi(data.replace(old, new, 1), case, False)


@pytest.mark.parametrize(
    "name,before,after",
    [
        ("boundary", b"startFace 2", b"startFace 4"),
        ("boundary", b"nFaces 3", b"nFaces 1"),
        ("boundary", b"skin {type wall", b"skin {type cyclic"),
        ("owner", b"0 0 0 0 1 1 1", b"0 0 0 0 1"),
        ("neighbour", b"\n1\n)", b"\n0\n)"),
        ("faces", b"3(2 4 0)", b""),
    ],
)
def test_rejects_topology_mismatch(case, name, before, after):
    path = case / "constant/polyMesh" / name
    raw = path.read_bytes()
    assert before in raw
    path.write_bytes(raw.replace(before, after))
    with pytest.raises(ValueError):
        check_initial_phi(_field(), case, False)


@pytest.mark.parametrize("bad", [b"NaN", b"0.01", b"0.01 0.02 0.03"])
def test_rejects_ascii_value_mismatch(case, bad):
    data = _field(False).replace(b"0.01 0.02", bad)
    with pytest.raises(ValueError):
        check_initial_phi(data, case, False)
