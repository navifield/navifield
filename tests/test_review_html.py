"""Run with python -B -m unittest -v test_review_html."""

import copy
import unittest

from navifield.review_html import render


def sample():
    keys = [{"probe": "001", "t": str(i)} for i in range(3)]
    return {
        "status": "descriptive",
        "solver_started": False,
        "difference_basis": "left - right",
        "group": "series",
        "left": "A",
        "right": "B",
        "quantity": "占比",
        "value": "fraction",
        "unit": "%",
        "unit_column": "单位",
        "difference_unit": "pp",
        "where": {"mode": "stable"},
        "project": "归档",
        "report": "report/file.html",
        "run_id": "r004",
        "comparison_id": "c123",
        "source_sha256": "a" * 64,
        "left_only": [],
        "right_only": [],
        "matched_count": 3,
        "max_absolute_difference": 0.25,
        "max_keys": keys[:2],
        "rows": [
            {
                "keys": keys[0],
                "left": 2.0,
                "right": 2.25,
                "difference": -0.25,
                "left_line": 2,
                "right_line": 8,
            },
            {
                "keys": keys[1],
                "left": 3.25,
                "right": 3.0,
                "difference": 0.25,
                "left_line": 3,
                "right_line": 7,
            },
            {
                "keys": keys[2],
                "left": 0.123456789123456,
                "right": 0.0,
                "difference": 0.123456789123456,
                "left_line": 4,
                "right_line": 6,
            },
        ],
    }


def preflight():
    return {
        "schema": "navifield.preflight/1",
        "solver_started": False,
        "counts": {"read_only": 1, "error": 1, "plannable": 1},
        "cases": [
            {
                "status": "read_only",
                "path": "输入甲",
                "application": "appA",
                "solver": "moduleB",
                "reason": "自定义边界",
                "next_action": "核对原生版本",
                "libraries": ["x.so"],
                "library_files": {"system/functions": ["x.so"]},
                "extra_sources": ["constant/fvModels"],
                "unsupported_boundaries": [{"file": "0/U", "type": "customPatch"}],
                "unreadable_metadata": ["0/k"],
            },
            {"status": "error", "path": "输入乙", "reason": "扫描失败"},
            {
                "status": "plannable",
                "path": "输入丙",
                "planned_applications": ["planC"],
            },
        ],
    }


class ReportTest(unittest.TestCase):
    def test_numeric_and_provenance(self):
        data = sample()
        before = copy.deepcopy(data)
        report = render(data, None)
        self.assertEqual(before, data)
        for term in (
            "0.25 pp（百分点）",
            "probe=001，t=0",
            "probe=001，t=1",
            "mode=stable",
            "<td>-0.25</td><td>0.25</td><td>2</td><td>8</td>",
            "0.123456789123456",
            "a" * 64,
            "report/file.html",
            "r004",
            "c123",
            "网格独立性",
            "时间步独立性",
            "未提供算例预检",
        ):
            self.assertIn(term, report)
        self.assertEqual(2, report.count('class="peak"'))
        self.assertEqual(3, report.count('<td class="key">001</td>'))

    def test_read_only_plan_and_error(self):
        report = render(sample(), preflight(), "复核时间窗")
        for term in (
            "输入甲",
            "输入乙",
            "输入丙",
            "appA",
            "moduleB",
            "system/controlDict",
            "x.so ← system/functions",
            "constant/fvModels",
            "customPatch ← 0/U",
            "0/k",
            "不能原样复算",
            "预检失败",
            "扫描失败",
            "planC",
            "尚未确认能否原样复算",
            "是否属于同一版本尚未核实",
            "复核时间窗",
        ):
            self.assertIn(term, report)

    def test_untrusted_strings(self):
        data, checks = sample(), preflight()
        xml = '</style><script>alert("X")</script>'
        checks["cases"][0]["reason"] = xml
        data["rows"][2]["keys"]["probe"] = xml
        data["quantity"] = xml
        report = render(data, checks, xml)
        self.assertNotIn("<script", report)
        self.assertGreaterEqual(report.count("&lt;script&gt;"), 5)
        self.assertIn("default-src 'none'", report)

    def test_reject_incomplete_or_inconsistent(self):
        for changes in (
            {"status": "partial"},
            {"left_only": [{}]},
            {"max_keys": []},
            {"matched_count": 2},
            {"max_absolute_difference": 0.01},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                render(dict(sample(), **changes), None)
        with self.assertRaises(ValueError):
            render(sample(), dict(preflight(), solver_started=True))

    def test_declared_unit(self):
        data = dict(sample(), unit="Pa", difference_unit="Pa", unit_column="(declared)")
        report = render(data, None)
        self.assertIn("左减右 [Pa]", report)
        self.assertIn("(declared)", report)
        self.assertNotIn("百分点", report)


if __name__ == "__main__":
    unittest.main()
