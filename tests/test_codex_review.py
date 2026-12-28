"""Exercise the optional skill from outside trusted product directories."""

import json
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INSTALL = REPO / "tools/install_codex_review.py"
PY = [sys.executable, "-I", "-B", "-X", "utf8"]
pytestmark = pytest.mark.skipif(
    sys.version_info < (3, 11), reason="Optional skill uses Python safe-path mode"
)


def invoke(cwd, *argv, ok=True):
    result = subprocess.run(
        [*PY, *argv],
        cwd=cwd,
        capture_output=True,
        encoding="utf8",
        check=False,
        timeout=50,
    )
    assert result.returncode == (0 if ok else 2), result.stderr + result.stdout
    return json.loads(result.stdout) if result.stdout else result.stderr


def setup_skill(cwd, *argv, ok=True):
    return invoke(cwd, INSTALL, "--skills-dir", cwd / "本地 skills", *argv, ok=ok)


def init(cwd, *argv):
    info = setup_skill(cwd, "--open-root", REPO, *argv)
    assert info["checks"]["open"]["available"]
    assert not info["checks"]["pro"]["available"]
    return Path(info["skill"]) / "scripts/nf.py"


def test_review_output_and_collision(tmp_path):
    launcher = init(tmp_path)
    (tmp_path / "inputs.csv").write_text(
        "run,x,p\nA,01,2.0\nB,01,2.3\n", encoding="utf-8"
    )
    cmd = [
        launcher,
        "review",
        "--csv",
        "inputs.csv",
        "--out",
        "report.html",
        "--group",
        "run",
        "--left",
        "A",
        "--right",
        "B",
        "--keys",
        "x",
        "--value",
        "p",
        "--unit",
        "Pa",
        "--quantity",
        "pressure",
        "--project",
        "out",
        "--note",
        "<img>",
    ]
    payload = invoke(tmp_path, *cmd)
    assert (
        payload["comparison"]["max_keys"] == [{"x": "01"}]
        and payload["preflight"] is None
    )
    assert json.loads((tmp_path / "report.json").read_bytes()) == payload
    assert "&lt;img&gt;" in (tmp_path / "report.html").read_text("utf8")
    assert invoke(tmp_path, *cmd, ok=False)["status"] == "invalid"
    assert json.loads((tmp_path / "report.json").read_bytes()) == payload


def test_migration_and_unmanaged_file(tmp_path):
    launcher = init(tmp_path)
    cfg = launcher.with_name("local.json")
    metadata = json.loads(cfg.read_bytes())
    import hashlib

    extra = launcher.with_name("review_html.py")
    metadata["files"]["scripts/review_html.py"] = hashlib.sha256(b"legacy").hexdigest()
    cfg.write_text(json.dumps(metadata), encoding="utf8")
    extra.write_bytes(b"edited")
    assert "Preserving local edit" in setup_skill(tmp_path, "--update", ok=False)
    assert extra.read_bytes() == b"edited"
    extra.write_bytes(b"legacy")
    assert setup_skill(tmp_path, "--update")["checks"]["open"]["available"]
    assert not extra.exists()


def test_open_only_from_unrelated_folder(tmp_path, monkeypatch):
    fake = tmp_path / "navifield"
    fake.mkdir()
    (fake / "__init__.py").write_text(
        "raise AssertionError('wrong origin')", encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    launcher = init(tmp_path, "--workspace", tmp_path)
    assert "navifield-cfd" in (tmp_path / "AGENTS.md").read_text("utf-8")
    assert invoke(tmp_path, launcher, "status")["open"]["core_sha256"]
    assert (
        invoke(tmp_path, launcher, "preflight", ".", ok=False)["counts"]["error"] == 1
    )
    assert invoke(tmp_path, launcher, "solve", ok=False)["solver_started"] is False
    table = tmp_path / "试验.csv"
    table.write_text("batch,x,p\nA,001,5.0\nB,001,6.2\n", encoding="utf-8-sig")
    out = invoke(
        tmp_path,
        launcher,
        "compare-table",
        "--csv",
        table.name,
        "--group",
        "batch",
        "--left",
        "A",
        "--right",
        "B",
        "--keys",
        "x",
        "--value",
        "p",
        "--unit",
        "Pa",
        "--quantity",
        "压力",
        "--project",
        "对照",
    )
    assert out["rows"][0]["keys"] == {"x": "001"}
    assert out["rows"][0]["difference"] == -1.2
    assert Path(out["project"], out["report"]).is_file()
    assert out["solver_started"] is False


def test_doi_and_method_search_are_distinct(tmp_path):
    launcher = init(tmp_path)
    found = invoke(
        tmp_path,
        launcher,
        "lookup",
        "--text",
        "10.1016/j.test.2016",
        "--search",
        "method=interFoam",
    )
    assert [x["kind"] for x in found["matches"]] == ["doi", "method"]
    assert found["solver_started"] is False


def test_preserve_workspace_and_local_edits(tmp_path):
    guide = tmp_path / "AGENTS.md"
    guide.write_bytes(b"user")
    assert "Preserving existing" in setup_skill(
        tmp_path, "--open-root", REPO, "--workspace", tmp_path, ok=False
    )
    assert guide.read_bytes() == b"user" and not (tmp_path / "本地 skills").exists()
    launcher = init(tmp_path)
    assert "Destination exists" in setup_skill(tmp_path, "--open-root", REPO, ok=False)
    assert "--pro-root required" in setup_skill(
        tmp_path, "--update", "--pro-revision", "next", ok=False
    )
    launcher.write_bytes(b"local change")
    assert "Preserving local edit" in setup_skill(tmp_path, "--update", ok=False)
    assert launcher.read_bytes() == b"local change"


def test_pro_can_be_added_and_change_is_detected(tmp_path):
    launcher = init(tmp_path)
    pro = tmp_path / "pro"
    files = runpy.run_path(str(launcher))["CORE"]["pro"]
    for name in files:
        path = pro / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            """print('{"schema":"navifield.pro.extensions/1","solver_started":false,"inference_started":false,"extensions":[]}')"""
            if name == files[0]
            else "",
            encoding="utf8",
        )
    info = setup_skill(
        tmp_path, "--update", "--pro-root", pro, "--pro-revision", "unit"
    )
    assert info["checks"]["open"]["available"] and info["checks"]["pro"]["available"]
    assert invoke(tmp_path, launcher, "pro-extensions")["extensions"] == []
    assert invoke(tmp_path, launcher, "preflight", "missing", ok=False)["counts"] == {
        "error": 1
    }
    (pro / files[-1]).write_bytes(b"# drift")
    assert (
        "changed" in invoke(tmp_path, launcher, "pro-extensions", ok=False)["message"]
    )
    assert not invoke(tmp_path, launcher, "status")["pro"]["available"]
    assert setup_skill(tmp_path, "--update", "--pro-root", pro)["checks"]["pro"][
        "available"
    ]

    checks = setup_skill(tmp_path, "--update", "--without-pro")["checks"]
    assert checks["open"]["available"] and not checks["pro"]["available"]
    assert (pro / files[0]).is_file()


def test_reject_redirected_parent(tmp_path):
    real = tmp_path / "parent"
    real.mkdir()
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(real), str(tmp_path / "link"))
    else:
        (tmp_path / "link").symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="Redirected"):
        runpy.run_path(str(INSTALL))["check_path"](tmp_path / "link" / "new")


def test_rollback_on_interrupted_update(tmp_path, monkeypatch):
    methods = runpy.run_path(str(INSTALL))
    existing = tmp_path / "existing"
    source = tmp_path / "source"
    parts = (*methods["PARTS"], methods["BINDING"])
    for root in [source, existing]:
        for name in parts:
            f = root / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(root.name.encode("ascii"))
    replace = Path.replace

    def fail_on_last(self, path):
        if Path(path).name == "local.json":
            raise PermissionError("busy")
        return replace(self, path)

    monkeypatch.setattr(Path, "replace", fail_on_last)
    with pytest.raises(PermissionError):
        methods["replace_managed"](
            existing,
            source,
            dict.fromkeys(parts, b"source"),
            dict.fromkeys(parts, b"existing"),
        )
    assert all((existing / name).read_bytes() == b"existing" for name in parts)
