"""Generated, local-only decision records. No model, trial, or solver calls."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from navifield import decision_digest as dd


def sha(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def message(rid="request-1", node="D6", tier="B", evidence=None):
    row = {
        "schema": "navifield.preprocess.decision-request.v1",
        "request_id": rid,
        "node": node,
        "tier": tier,
        "input_step_sha256": "a" * 64,
        "case_goal": {},
        "question": "Choose a repair",
        "action_source_sha256": {"fix": "b" * 64},
        "executable_actions": ["fix"],
        "frozen_uids": [],
        "drilldown": [],
        "limits": {"max_drilldown_calls": 5},
        "evidence": evidence or {"failure_summary_sha256": "c" * 64, "location_count": 3},
        "options": [
            {
                "id": "repair",
                "action": "fix",
                "params": {"api_key": "do-not-print"},
                "consequence": {"trial_status": "measured", "cells": 420},
            },
            {"id": "human", "action": "escalate", "params": {}},
        ],
        "default_option": "human",
    }
    row["evidence_sha256"] = sha({k: v for k, v in row.items() if k != "request_id"})
    return row


class TestDecisionDigest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def save(self, name, obj):
        target = self.root / name
        target.parent.mkdir(exist_ok=True, parents=True)
        text = "\n".join(json.dumps(row) for row in obj) if name.endswith(".jsonl") else json.dumps(obj)
        target.write_text(text, encoding="utf-8")
        return target

    def invoke(self, *args, code=0):
        parser = argparse.ArgumentParser()
        dd.register(parser.add_subparsers())
        ns = parser.parse_args(["decision-digest", *map(str, args), "--json"])
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            self.assertEqual(dd.run(ns), code)
        output = capture.getvalue()
        self.assertNotIn("do-not-print", output)
        result = json.loads(output)
        self.assertFalse(result["approved"] or result["solver_started"] or result["model_called"])
        return result

    def test_all_nodes_and_tier_boundaries(self):
        for i in range(1, 7):
            self.save(
                f"decisions/requests/{i}.json",
                message(f"q{i}", f"D{i}", ("C", "B", "A")[i % 3]),
            )
        result = self.invoke(self.root)
        self.assertEqual(result["unique_requests"], 6)
        self.assertEqual(
            [r["review"] for r in result["rows"][:3]],
            ["human_confirmation", "record_only", "human_decision"],
        )
        self.assertTrue(all(r["usage"] is None for r in result["rows"]))
        self.assertEqual(self.invoke(self.root, "--request-id", "q3")["rows"][0]["node"], "D3")

    def test_exact_duplicate_and_same_failure_are_different(self):
        a = self.save("a.json", message())
        b = self.save("b.json", message("another-run"))
        c = self.save(
            "c.json",
            message(
                "changed",
                evidence={"failure_summary_sha256": "c" * 64, "location_count": 2},
            ),
        )
        result = self.invoke(a, b, c)
        self.assertEqual((result["repeated_requests"], result["repeated_failures"]), (1, 1))
        self.assertNotIn("options", result["rows"][1])
        self.assertEqual(result["rows"][2]["delta"]["metric_changes"]["location_count"], [3, 2])
        self.assertEqual(result["rows"][2]["same_failure_as"], "request-1")

    def test_trial_only_read_when_requested_with_binding(self):
        trial = {
            "action": "fix",
            "consequence": {
                "shared_volume_mm3": 3,
                "status": "measured",
                "password": "do-not-print",
            },
        }
        request = message(evidence={"trial_record_sha256_by_option": {"repair": sha(trial)}})
        path = self.save("request.json", request)
        details = self.save("request.detail.json", {"trial_records": {"repair": trial}})
        before = (details.stat().st_mtime_ns, path.stat().st_mtime_ns)
        row = self.invoke(path, "--evidence", "trial:repair")["rows"][0]
        self.assertEqual(row["expanded"]["rows"][0]["shared_volume_mm3"], 3)
        self.assertEqual(before, (details.stat().st_mtime_ns, path.stat().st_mtime_ns))
        trial["consequence"]["shared_volume_mm3"] = 20
        self.save("request.detail.json", {"trial_records": {"repair": trial}})
        self.invoke(path)
        self.invoke(path, "--evidence", "trial:repair", code=2)
        self.invoke(path, "--evidence", "../outside", code=2)

    def test_receipts_do_not_count_prompt_hits_as_decision_replay(self):
        request = message()
        f = self.save("requests/one.json", request)
        start = {
            "event": "model_request_started",
            "request_attempt_id": "try1",
            "model_calls": 1,
        }
        events = [
            {
                "event": "requested",
                "node": "D6",
                "tier": "B",
                "evidence_sha256": request["evidence_sha256"],
            },
            start,
            {
                "event": "model_usage",
                "request_attempt_id": "try1",
                "model_calls": 1,
                "prompt_tokens": 8,
                "prompt_cache_hit_tokens": 6,
                "prompt_cache_miss_tokens": 2,
                "completion_tokens": 2,
                "total_tokens": 10,
            },
        ]

        def replay():
            self.save(
                "ledger.jsonl",
                [dict(e, request_id=request["request_id"]) for e in events],
            )
            return self.invoke(f)["rows"][0]

        row = replay()
        self.assertEqual(row["cache"], "not_recorded")
        self.assertEqual((row["usage"]["model_calls"], row["usage"]["total_tokens"]), (1, 10))
        events.extend([dict(start, request_attempt_id="try2"), {"event": "cache_suggestion"}])
        row = replay()
        self.assertEqual(row["cache"], "cache_suggestion")
        self.assertEqual(row["usage"]["model_calls"], 2)
        self.assertIsNone(row["usage"]["total_tokens"])
        self.assertEqual(row["confirmation_receipt"], "not_matched")

    def test_d6_receipt_replay_and_tamper(self):
        summary = {
            "schema": "navifield.preprocess.mesh-failure-summary.v1",
            "node": "D6",
            "ladder_exhausted": True,
            "attempts": [
                {"label": "s1", "reason": "TIMEOUT", "metrics": {"cells": None}},
                {
                    "label": "s2",
                    "metrics": {"cells": 55},
                    "checkmesh": [{"max_skewness": 6}],
                },
            ],
        }
        summary["summary_sha256"] = sha(summary)
        params = {"failure_summary": summary}
        identity = {"input_sha256": "a" * 64, "request_evidence_sha256": "c" * 64}
        attempt = {
            "params": params,
            "params_sha256": sha(params),
            "verdict": "fail",
            "reason": "TIMEOUT",
            "binding": {"identity": identity},
            "seconds": 1800.2,
        }
        stage = {"attempts": [attempt]}
        ref = {
            "node": "D6",
            "tier": "B",
            "option_id": "local_refine",
            "request_id": "run1",
        }
        result = {"action_stage": stage}
        report = {
            "scope": "D6_EXISTING_FAILURES_SINGLE_ATTEMPT",
            "stages": [stage],
            "solver": "NOT_RUN",
            "decisions": {
                "requests": [ref],
                "execution": {"result": result},
                "mesh_acceptance": "FAIL",
            },
        }
        answer = {
            "request_id": "run1",
            "option_id": "local_refine",
            "evidence_sha256": "c" * 64,
            "human_confirmation": {"name": "do-not-print"},
        }
        events = [
            {
                "event": "requested",
                "node": "D6",
                "tier": "B",
                "evidence_sha256": "c" * 64,
            },
            {"event": "human_confirmed", "answer_sha256": sha(answer)},
            {"event": "answered", "answer": answer},
            {"event": "execution_failed", "result": result},
        ]
        self.save("report.json", report)
        self.save("ledger.jsonl", [dict(e, request_id="run1") for e in events])
        row = self.invoke(self.root, "--evidence", "mesh_attempts")["rows"][0]
        self.assertEqual(row["confirmation_receipt"], "matched")
        self.assertEqual(row["single_attempt"]["reason"], "TIMEOUT")
        self.assertNotIn("cells", row["expanded"]["rows"][0])
        self.assertEqual(row["expanded"]["rows"][1]["checks"][0]["max_skewness"], 6)
        attempt["verdict"] = "pass"
        self.save("report.json", report)
        self.invoke(self.root, code=2)

    def test_untrusted_inputs_and_no_raw_echo(self):
        msg = message()
        msg["question"] = "secret do-not-print"
        path = self.save("case.json", msg)
        self.invoke(path, code=2)
        msg["evidence_sha256"] = sha(
            {k: v for k, v in msg.items() if k not in ("evidence_sha256", "request_id")}
        )
        self.save("case.json", msg)
        self.invoke(path)
        self.invoke(self.root / ".." / self.root.name / "case.json", code=2)
        os.link(path, self.root / "other.json")
        self.invoke(path, code=2)
        self.invoke("//example.invalid/share/case.json", code=2)

    def test_bounded_many_unique_records(self):
        for i in range(45):
            self.save(f"requests/{i}.json", message(f"r{i}", evidence={"location_count": i}))
        result = self.invoke(self.root)
        self.assertGreater(result["omitted"], 0)
        self.assertLess(len(dd._canonical(result)), 16 * 1024)
        self.assertEqual(result["omitted"] + len(result["rows"]), 45)
