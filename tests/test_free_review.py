"""Exercise the same public workflow with no optional provider or Pro binding."""

import json
from pathlib import Path

import pytest

from navifield import review
from navifield.local_cli import main


def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "table.csv"
    source.write_text(
        "mode,group,key,p,unit\non,left,01,5,Pa\non,right,01,1,Pa\n",
        encoding="utf-8-sig",
    )
    folder = tmp_path / "cases" / "case-A" / "system"
    folder.mkdir(parents=True)
    (folder / "controlDict").write_text(
        'application interFoam;\nlibs ("libExternal.so");\n'
    )
    return [
        "review",
        "--csv",
        "table.csv",
        "--group",
        "group",
        "--left",
        "left",
        "--right",
        "right",
        "--where",
        "mode=on",
        "--keys",
        "key",
        "--value",
        "p",
        "--unit",
        "Pa",
        "--quantity",
        "pressure",
        "--cases",
        "cases",
        "--note",
        "old judgement",
        "--project",
        "project",
        "--out",
        "v1.html",
    ]


def test_implicit_evidence_path_is_new_and_stays_beside_report(
    tmp_path, monkeypatch, capsys
):
    args = setup(tmp_path, monkeypatch)
    idx = args.index("--project")
    del args[idx : idx + 2]
    args[-1] = "reports/pairs.html"
    conflict = tmp_path / "reports/pairs.evidence"
    conflict.mkdir(parents=True)
    assert main(args) == 2
    assert not list(conflict.iterdir())
    capsys.readouterr()
    args[-1] = "fresh/pairs.html"
    assert main([*args, "--brief"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert Path(result["project"]) == Path("fresh/pairs.evidence")
    assert Path(result["project"]).is_dir() and Path(result["record"]).is_file()


def test_reports_can_share_the_new_project_folder(tmp_path, monkeypatch, capsys):
    args = setup(tmp_path, monkeypatch)
    assert main(args[:-1] + ["nonproject/nested/v1.html"]) == 2
    capsys.readouterr()
    assert not (tmp_path / "nonproject").exists()
    assert main(args[:-1] + ["project/nested/v1.html"]) == 0
    assert (tmp_path / "project/nested/v1.json").is_file()
    assert main(args[:-1] + ["project/nested/v1.html"]) == 2


def test_brief_keeps_complete_record(tmp_path, monkeypatch, capsys):
    args = setup(tmp_path, monkeypatch)
    assert main([*args, "--brief", "--mesh-counts"]) == 0
    compact = json.loads(capsys.readouterr().out)
    assert compact["matched"] == 1 and compact["rows"][0]["difference"] == 4
    assert compact["mesh_inventory"][0]["quality_verified"] is False
    assert "preflight" not in compact
    assert json.loads((tmp_path / "v1.json").read_text("utf8"))["preflight"]["cases"]
    assert "网格规模与证据" in (tmp_path / "v1.html").read_text("utf8")


def test_open_review_and_reuse(tmp_path, monkeypatch, capsys):
    args = setup(tmp_path, monkeypatch)
    assert main(args) == 0
    initial = json.loads(capsys.readouterr().out)
    assert initial["preflight"]["counts"] == {"read_only": 1}
    assert initial["preflight"]["cases"][0]["libraries"] == ["libExternal.so"]
    html = (tmp_path / "v1.html").read_text("utf8")
    assert (
        "NaviField Open" in html and "NF Pro" not in html and "libExternal.so" in html
    )
    second = tmp_path / "new.csv"
    second.write_text(
        "mode,group,key,p,unit\non,left,01,2,Pa\non,right,01,6,Pa\noff,left,01,8,Pa\n"
    )
    assert (
        main(
            [
                "review",
                "--reuse",
                "v1.json",
                "--csv",
                "new.csv",
                "--project",
                "other",
                "--out",
                "v2.html",
            ]
        )
        == 0
    )
    record = json.loads(capsys.readouterr().out)
    assert record["note"] == "" and record["preflight"] is None
    assert record["comparison"]["rows"][0]["difference"] == -4
    assert (
        record["comparison"]["source_sha256"] != initial["comparison"]["source_sha256"]
    )
    assert record["comparison"]["rows"][0]["keys"] == {"key": "01"}


def test_client_must_select_outputs_and_conditions(tmp_path, monkeypatch, capsys):
    args = setup(tmp_path, monkeypatch)
    assert main(args[:-1] + ["cases/case-A/report.html"]) == 2
    assert "outside" in json.loads(capsys.readouterr().out)["message"]
    assert not (tmp_path / "project").exists()
    assert (
        main(["review", "--csv", "table.csv", "--project", "out", "--out", "v1.html"])
        == 2
    )
    assert not (tmp_path / "v1.json").exists()
    assert not (tmp_path / "out").exists()


def test_missing_preflight_and_invalid_reuse_do_not_generate_output(
    tmp_path, monkeypatch, capsys
):
    args = setup(tmp_path, monkeypatch)
    args[args.index("cases")] = "missing"
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "preflight_failed"
    assert not (tmp_path / "v1.html").exists()
    (tmp_path / "bad.json").write_bytes(
        b'{"schema":"navifield.review/1","comparison":null}'
    )
    assert main(args + ["--reuse", "bad.json"]) == 2
    assert not (tmp_path / "project").exists()


def test_exclusive_pair_preserves_user_file(tmp_path):
    page = tmp_path / "saved.html"
    record = tmp_path / "saved.json"
    page.write_text("existing")
    with pytest.raises(FileExistsError):
        review._save(page, record, "new", "{}")
    assert page.read_text() == "existing"
    assert not record.exists()
