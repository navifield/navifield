"""Inspect literal OpenFOAM inputs and return candidate application names only."""

from __future__ import annotations

import gzip
import math
import re
import stat
from pathlib import Path

from .foam_checks import _mesh, can_switch, check_native, control_settings
from .foam_compat import check_foundation
from .foam_materials import check_materials, time_scheme, viscosity

CONTROL = "system/controlDict"
SOLUTION = "system/fvSolution"
SCHEMES = "system/fvSchemes"
MESH = "constant/polyMesh/"
CORE = ("points", "faces", "owner", "neighbour", "boundary")
MATERIAL = "constant/transportProperties"
THERMO = "constant/thermophysicalProperties"
MOTION = "constant/dynamicMeshDict"
TURB = "constant/turbulenceProperties"
FIELDS = ("U", "p", "k", "omega", "nut", "T", "alphat", "pointDisplacement", "rho")
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
WORD = r"[A-Za-z_][A-Za-z0-9_.-]*"
DIMS = {
    "U": (0, 1, -1, 0, 0, 0, 0),
    "T": (0, 0, 0, 1, 0, 0, 0),
    "nut": (0, 2, -1, 0, 0, 0, 0),
    "omega": (0, 0, -1, 0, 0, 0, 0),
    "k": (0, 2, -2, 0, 0, 0, 0),
    "pointDisplacement": (0, 1, 0, 0, 0, 0, 0),
    "rho": (1, -3, 0, 0, 0, 0, 0),
    "alphat": (1, -1, -1, 0, 0, 0, 0),
}
BOUNDARIES = {
    "patch",
    "wall",
    "empty",
    "cyclicAMI",
    "symmetry",
    "symmetryPlane",
    "wedge",
    "slip",
    "noSlip",
    "fixedValue",
    "zeroGradient",
    "pressureInletOutletVelocity",
    "inletOutlet",
    "movingWallVelocity",
    "rotatingWallVelocity",
    "uniformFixedValue",
    "uniformTotalPressure",
    "uniformInterpolatedDisplacement",
    "calculated",
    "totalPressure",
    "inletOutletTotalTemperature",
    "totalTemperature",
    "compressible::alphatWallFunction",
    "nutkWallFunction",
    "kqRWallFunction",
    "omegaWallFunction",
    "flowRateInletVelocity",
}


def _is_link_or_reparse(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def existing(root: Path, relative: str) -> Path:
    """Check each component, including any motion samples outside the three input trees."""
    parts = relative.split("/")
    if any(not p or p in (".", "..") or re.search(r"[:\\\0]", p) for p in parts):
        raise ValueError("不支持的相对路径")
    path = root
    for part in parts:
        path = path / part
        if _is_link_or_reparse(path):
            raise ValueError(f"拒绝链接或重解析点 {part}")
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            if info.st_nlink != 1:
                raise ValueError(f"拒绝硬链接 {part}")
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"拒绝特殊文件 {part}")
    path.resolve(strict=True).relative_to(root)
    return path


def require(value, message):
    if not value:
        raise ValueError(message)


def clean(text):
    return re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", " ", text)


def scalar(text, key):
    found = re.findall(r"(?:^|[\s{};])" + re.escape(key) + r"\s+([^;{}]+);", text)
    return found[0].strip() if len(found) == 1 else ""


def masked(data):
    """Skip only length-delimited native scalar/vector arrays, never rewrite them."""
    if not re.search(rb"\bformat\s+binary\s*;", data[:2048]):
        return data.decode("utf-8-sig")
    require(b"LSB;label=32;scalar=64" in data[:2048], "二进制输入需要 LSB 32/64")
    pos = 0
    parts = []
    pattern = re.compile(rb"nonuniform\s+List<(scalar|vector)>\s*(\d+)\s*\(")
    while m := pattern.search(data, pos):
        parts.append(data[pos : m.end()])
        pos = m.end() + int(m[2]) * 8 * (3 if m[1] == b"vector" else 1)
        require(data[pos : pos + 1] == b")", "非均匀初场数组长度与编译规格不符")
    parts.append(data[pos:])
    return b"".join(parts).decode("utf8")


def guard(text):
    require(
        not re.search(
            r"#|\$|[\\\x00\x60]|(?:^|[\s;{}])(?:libs|[A-Za-z0-9_]*Libs|code\w*|[A-Za-z0-9_]*coded\w*|execute|systemCall|functionObjectLibs|file|fileName|tableFile|externalFile|expression|redirectType)(?=[\s({;])",
            text,
            re.MULTILINE | re.IGNORECASE,
        ),
        "存在外部依赖、变量或可执行代码，仅允许查看",
    )
    require(
        "../" not in text and not re.search(r'["\s](?:/|[A-Za-z]:)', text),
        "外部路径未获支持",
    )


def syntax(path, data):
    s = clean(masked(data))
    if path == MOTION:
        lib = r'\bmotionSolverLibs\s*\(\s*"?libfvMotionSolvers(?:\.dll)?"?\s*\)\s*;'
        require(
            len(re.findall(lib, s)) == 1
            and scalar(s, "dynamicFvMesh") == "dynamicMotionSolverFvMesh"
            and scalar(s, "solver") == "displacementLayeredMotion",
            "运动求解器或依赖未核验",
        )
        guard(re.sub(lib, "", s))
    else:
        guard(s)
    if path.startswith("0/") or path == MESH + "boundary":
        kinds = set(re.findall(r"\btype\s+([^\s;]+)\s*;", s))
        require(kinds and kinds <= BOUNDARIES, "存在未经核验的边界类型")
    return s


def discover(folder):
    """Recognise standard input files only. Keep incomplete and multi-region inputs browseable."""
    names = []
    for group in ("0", "constant", "system"):
        if not (folder / group).is_dir():
            continue
        for f in existing(folder, group).rglob("*"):
            name = f.relative_to(folder).as_posix()
            existing(folder, name)
            if (
                f.is_file()
                and "triSurface" not in f.parts
                and not f.suffix.lower()
                in {".stl", ".step", ".stp", ".obj", ".vtk", ".vtp", ".msh", ".log"}
            ):
                names.append(name)
    require(names, "未发现 0、constant 或 system 输入")
    return sorted(names)


def plan(root: Path) -> list[str]:
    """List candidates for a fresh start only. Preflight must check the tree first."""
    names = discover(root)
    require(CONTROL in names, "缺少主 controlDict，可能只有区域或几何资料")
    c = clean(existing(root, CONTROL).read_text(encoding="utf-8-sig"))
    require(
        not re.search(r"#|\$|\b(?:coded\w*|codeStream|systemCall)\b", c),
        "计算控制含外部依赖或可执行指令",
    )
    control_head = control_settings(c)
    src = scalar(control_head, "application")
    require(
        src in {"simpleFoam", "rhoPimpleFoam", "foamRun", "pimpleFoam"},
        "当前应用不在已核验执行范围",
    )
    require(
        "constant/regionProperties" not in names
        and not any(re.match(r"system/[^/]+/fvSchemes", n) for n in names),
        "多区域输入仅可查看",
    )
    require(
        not any(
            n.endswith(
                (
                    "/fvOptions",
                    "/fvModels",
                    "/fvConstraints",
                    "/MRFProperties",
                    "/porosityProperties",
                    "/radiationProperties",
                )
            )
            for n in names
        ),
        "存在附加源项或参考系，不能忽略",
    )
    require(all(MESH + n in names for n in CORE), "缺少完整的五份网格拓扑")
    require(
        all(k in names for k in (SOLUTION, SCHEMES, "0/U", "0/p")),
        "缺少速度、压力或数值字典",
    )
    require(float(scalar(control_head, "startTime")) == 0, "本版仅支持从 0 初场启动")
    delta = float(scalar(control_head, "deltaT"))
    require(math.isfinite(delta) and delta > 0, "时间步无效")
    mesh = [
        k
        for k in names
        if k in {MESH + n for n in (*CORE, "pointZones", "faceZones", "cellZones")}
    ]
    headers = {}
    for k in mesh:
        path = existing(root, k)
        with path.open("rb") as f:
            head = f.read(8192)
            if k != MESH + "boundary":
                headers[k] = head.decode("ascii", errors="replace")
            require(re.search(rb"\bformat\s+ascii\s*;", head), "仅支持 ASCII 网格")
            f.seek(0)
            for chunk in iter(lambda: f.read(4 * 1024**2), b""):
                require(
                    b"#" not in chunk and b"$" not in chunk and b"\0" not in chunk,
                    "网格包含指令或二进制内容",
                )
    selected = [
        k
        for k in names
        if k
        in {
            SCHEMES,
            SOLUTION,
            MATERIAL,
            THERMO,
            TURB,
            MOTION,
            "constant/momentumTransport",
            "constant/physicalProperties",
            MESH + "boundary",
        }
        or k in {"0/" + f for f in FIELDS}
    ]
    raw = {k: existing(root, k).read_bytes() for k in selected}
    expression = b"exprFixedValue" in raw["0/U"]
    txt = {k: syntax(k, v) for k, v in raw.items() if k != "0/U" or not expression}
    if expression:
        from .foam_velocity import validated_velocity

        txt["0/U"] = validated_velocity(root, raw)
    boundary = txt[MESH + "boundary"]
    patches = re.findall(r"(" + WORD + r")\s*\{\s*type\s+([\w:]+)\s*;", boundary)
    require(
        patches
        and len(patches) == len(re.findall(r"\bnFaces\s+\d+;", boundary))
        and len(dict(patches)) == len(patches),
        "网格边界声明不完整",
    )
    pnames = set(dict(patches))
    require(sum(t == "patch" for _, t in patches) >= 2, "至少需要两个可积分开口")
    compressible = src == "rhoPimpleFoam"
    moving = MOTION in names
    converted = src == "foamRun"
    fields = {}
    for k, t in txt.items():
        if not k.startswith("0/"):
            continue
        dims = tuple(map(int, scalar(t, "dimensions").strip("[]").split()))
        field = k[2:]
        wanted = (
            ((1, -1, -2, 0, 0, 0, 0) if compressible else (0, 2, -2, 0, 0, 0, 0))
            if field == "p"
            else DIMS[field]
        )
        require(dims == wanted, "初场量纲不匹配 " + field)
        bc = t.split("boundaryField")[-1]
        declared = re.findall(r"(" + WORD + r")\s*\{\s*type\s+([\w:]+)\s*;", bc)
        require(
            set(dict(declared)) == pnames and len(declared) == len(pnames),
            "网格与字段边界集合不符 " + field,
        )
        fields[field] = dict(declared)
    if converted:
        require(
            scalar(control_head, "solver") == "incompressibleFluid" and not moving,
            "仅支持固定网格不可压模块的语义转换",
        )
        check_foundation(txt)
        _mesh({**txt, **headers})
    else:
        check_native({**txt, CONTROL: c, **headers}, compressible, from_initial=True)
        txt.pop(MESH + "boundary")
    require(converted or TURB in txt, "缺少流动模型")
    model = "RAS" if converted else scalar(txt[TURB], "simulationType")
    require(model in ("laminar", "RAS"), "未知流动模型")
    if model == "RAS" and not converted:
        require(
            scalar(txt[TURB], "RASModel") == "kOmegaSST"
            and {"k", "omega", "nut"} <= fields.keys(),
            "湍流模型或初场未适配",
        )
    require(not moving or compressible, "当前动网格仅支持已核验的可压缩运动配置")
    if compressible:
        require(
            THERMO in txt
            and {"T", "alphat"} <= fields.keys()
            and "PIMPLE" in txt[SOLUTION]
            and re.search(r"\bdefault\s+Euler\s*;", txt[SCHEMES]),
            "可压缩 Euler PIMPLE 热力配置不完整",
        )
        require(
            scalar(txt[THERMO], "equationOfState") == "perfectGas", "当前仅核验理想气体"
        )
        if moving:
            require(
                {"pointDisplacement"} <= fields.keys()
                and {MESH + "cellZones", MESH + "faceZones"} <= set(mesh),
                "缺少动网格区域或位移输入",
            )
        apps = [src]
    elif converted:
        # The checked Foundation subset is steady SIMPLE without a pressure reference.
        apps = ["simpleFoam", "pimpleFoam"]
    else:
        require(
            MATERIAL in txt and scalar(txt[MATERIAL], "transportModel") == "Newtonian",
            "仅支持常运动黏度牛顿流体",
        )
        require(viscosity(txt[MATERIAL]), "运动黏度量纲或定义不明确")
        steady = time_scheme(txt[SCHEMES]) == "steadyState"
        require(
            steady == (src != "pimpleFoam")
            and ("SIMPLE" if steady else "PIMPLE") in txt[SOLUTION],
            "算法与时间离散不匹配",
        )
        apps = ["simpleFoam"] if steady else ["pimpleFoam"]
        if steady and can_switch(txt[SOLUTION]):
            try:
                time_scheme(txt[SCHEMES], switch=True)
            except ValueError:
                pass
            else:
                apps.append("pimpleFoam")
    drivers = motion_inputs(root, txt.get("0/pointDisplacement", ""))
    if "0/phi" in names:
        require(
            not moving and not converted and src == "simpleFoam",
            "初始面通量需固定网格原生稳态，不能静默替换",
        )
        from .foam_flux import check_initial_phi

        check_initial_phi(existing(root, "0/phi").read_bytes(), root, compressible)
        selected.append("0/phi")
        apps = [src]
    support = set(selected) | set(mesh) | set(drivers) | {CONTROL}
    ignored = {
        "system/" + f
        for f in (
            "blockMeshDict",
            "decomposeParDict",
            "meshQualityDict",
            "snappyHexMeshDict",
            "surfaceFeaturesDict",
            "surfaceFeatureExtractDict",
            "topoSetDict",
            "createPatchDict",
            "checkMeshDict",
        )
    }
    # A same-directory backup never substitutes for its primary, and .gz is live.
    ignored.update(
        k
        for k in names
        if any(
            k.startswith(p + ".") and p in names
            for p in (CONTROL, SOLUTION, SCHEMES, "constant/momentumTransport")
        )
        and not k.lower().endswith(".gz")
    )
    unknown = set(names) - support - ignored
    require(
        not unknown,
        "存在未适配的初场、源项或网格依赖，仅可查看　" + "、".join(sorted(unknown)[:3]),
    )
    require(not (converted and (MATERIAL in names or TURB in names)), "物性来源不唯一")
    if not converted:
        check_materials(txt, patches, fields, compressible)
    return apps


def driver_metadata(data):
    # A length-delimited literal vector list can dominate a motion series. Validate
    # its alphabet before omitting the numbers from the dictionary safety scan.
    if not re.search(rb"\bformat\s+binary\s*;", data[:2048]):
        m = re.search(
            rb"\binternalField\s+nonuniform\s+List<vector>\s+(\d+)\s*\(", data
        )
        if m:
            end = data.find(b";", m.end())
            body = data[m.end() : end]
            require(
                end > m.end()
                and body.count(b"(") == int(m[1])
                and body.count(b")") == int(m[1]) + 1
                and not body.translate(None, b"0123456789()eE+-. \r\n\t"),
                "非数值位移数组",
            )
            data = data[: m.end()] + b")" + data[end:]
    return clean(masked(data))


def motion_inputs(root, point):
    if "uniformInterpolatedDisplacement" not in point:
        return []
    refs = set(re.findall(r"\bfield\s+(" + WORD + r")\s*;", point))
    require(refs and not refs.intersection(FIELDS), "位移驱动引用不明确")
    files = []
    for field in sorted(refs):
        frames = []
        for d in root.iterdir():
            if not re.fullmatch(NUMBER, d.name) or not d.is_dir():
                continue
            for ext in ("", ".gz"):
                rel = f"{d.name}/{field}{ext}"
                try:
                    src = existing(root, rel)
                except FileNotFoundError:
                    continue
                if not src.is_file():
                    continue
                if ext:
                    with gzip.open(src) as stream:
                        data = stream.read(128 * 1024**2 + 1)
                else:
                    require(src.stat().st_size <= 128 * 1024**2, "位移场过大")
                    data = src.read_bytes()
                require(len(data) <= 128 * 1024**2, "位移场解压超限")
                t = driver_metadata(data)
                guard(t)
                require(
                    scalar(t, "object") == field
                    and scalar(t, "class") == "pointVectorField"
                    and tuple(map(int, scalar(t, "dimensions").strip("[]").split()))
                    == DIMS["pointDisplacement"],
                    "位移驱动内容或单位不匹配",
                )
                require(float(d.name) not in frames, "位移采样时刻重复")
                frames.append(float(d.name))
                files.append(rel)
        require(len(frames) > 1 and min(frames) == 0, "插值运动缺少完整时间序列")
    return sorted(files)
