"""Exercise order filtering, scope changes and evidence through production APIs."""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile
import unittest

from test_wk_functional import AGENT, MatrixFixture, run_wk
from application_services import discover_artifacts, seal_candidate, submit_review
from artifact_identity import identity
from candidate_inputs import GROUPS
from diagnostic_io import digest_manifest
from document_core import acceptance, evidence, requirement_doc
from publish_candidate import recover_publish
from runtime import long_task, request_intake
from runtime._long_task.command_evidence import run_and_register

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "order_filter"
REVISION = "108b7e8c9587c5d05f3c5792084bb1c019c9182d"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def candidate(root, results):
    files = {"sourceFiles": [root / "orders.py"], "dependencyFiles": [root / "requirement.md",
             root / "check_orders.py"], "evidenceFiles": results}
    value = {"artifactId": "ORD-FILTER", "revision": REVISION, "verification": {}}
    for group, key in GROUPS.items():
        entries = [{"path": path.relative_to(root).as_posix(), "sha256": digest(path)} for path in files[group]]
        value[group] = entries
        value[key] = value["verification"][key] = digest_manifest(entries)
    return value


class OrderExercise(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "订单 服务"
        shutil.copytree(SAMPLE, self.root)
        # Never attach a previous independent review to a changed exercise.
        for name, expected in {
            "orders.py": "8dc3901eb81f51aacf0f743a5720e6b584c97c6f8537d0266336c908a3dc60d6",
            "check_orders.py": "d260fd77b099e9b7720716193cc0de6433fe0c89d6b003a427094fc04c684175",
            "requirement.md": "f851956545e5f08390b846104990e852487521acc4d7c0501ac9d3e2e1aed13f",
        }.items():
            self.assertEqual(expected, digest(self.root / name), name)

    def start(self, *flags):
        code, task, _, err = run_wk(["start", "--doc-root", str(self.root / "project_doc"),
            "--version", "V_TEST", *flags, "--apply"])
        self.assertEqual(0, code, err)
        self.task = Path(task["taskDir"])
        code, begin, _, err = run_wk(["begin", "--task-dir", str(self.task)])
        self.assertEqual(0, code, err)
        self.owner = begin["requiredAgent"]
        self.phase = begin["currentPhase"]
        code, started, _, err = run_wk(["begin", "-g", self.owner, "--task-dir", str(self.task),
                                        "--task-id", begin["taskId"], "--apply"])
        self.assertEqual(0, code, err)
        self.attempt = started["attempt"]["attemptId"]

    def execute(self, case, revision, expected):
        python = f'"{sys.executable}"' if os.name == "nt" else shlex.quote(sys.executable)
        result = run_and_register(self.task, agent=self.owner, command=f"{python} -B check_orders.py {case}",
            revision=revision, phase=self.phase, cwd=self.root, mutation_scope="taskFacts",
            timeout=30, scope_refs=[case], attempt_id=self.attempt)
        self.assertEqual(expected, result["exitCode"], result)
        entry = evidence.require_evidence(self.task, result["evidenceId"], expected_revision=revision,
                                          expected_phase=self.phase)
        self.assertEqual(result["commandResultRef"], entry["command_result_ref"])
        return result

    def test_order_acceptance_and_sealed_inputs(self):
        self.start("-f", "订单列表按状态筛选", "--classification", "new-requirement")
        results = []
        for i, case in enumerate(("OrderTests.test_filter", "OrderTests.test_page OrderTests.test_toggle"), 1):
            result = self.execute(case, REVISION, 0)
            results.append(self.task / result["commandResultRef"])
            key = f"AC-ORD-{i}"
            assertion = f"ASRT-ORD-{i}"
            acceptance.add_assertion(self.task, assertion_id=assertion, acceptance_id=key,
                statement=case, assertion_type="COMMAND_EXIT", phase=self.phase, revision=REVISION,
                blocking=True, parameters={"expected": 0, "operator": "EQUALS"},
                source_refs=[f"requirement.md#{key}"])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = acceptance.command_verify(argparse.Namespace(task_dir=self.task, agent="TestAgent",
                    assertion_id=assertion, evidence_id=[result["evidenceId"]]))
            self.assertEqual(0, code, output.getvalue())
            verified = json.loads(output.getvalue())
            self.assertEqual(("VERIFIED", REVISION, [result["evidenceId"]]),
                (verified["status"], verified["revision"], verified["evidence_ids"]))
        descriptor = candidate(self.root, results)
        archive, inputs = self.root / "archive.json", self.root / "inputs.json"
        sealed = seal_candidate(self.root, descriptor, archive, inputs)
        self.assertEqual("PASSED", sealed["status"], sealed)
        self.assertEqual("COMMITTED", recover_publish(archive, inputs)["commitState"])
        self.assertEqual(REVISION, sealed["archive"]["revision"])
        self.assertEqual(2, len(sealed["review"]["inputs"]["evidenceFiles"]))
        print("ORD-FILTER", REVISION, "AC-ORD-1 AC-ORD-2", sealed["archive"]["reviewInputDigest"])
        # A changed requirement may not reuse the prior review input set.
        history = [digest(p) for p in [archive, inputs, *results]]
        with (self.root / "requirement.md").open("a", encoding="utf-8") as out:
            out.write("每页改为三条。")
        output = self.root / "decision.json"
        rejected = submit_review(sealed["archive"], sealed["review"], output, "APPROVED",
                                 current=descriptor, root=self.root)
        self.assertEqual("CURRENT_INPUT_INVALID", rejected["code"])
        self.assertFalse(output.exists())
        self.assertEqual(history, [digest(p) for p in [archive, inputs, *results]])

    def test_bug_keeps_red_and_green_command_evidence(self):
        self.start("-b", "订单列表切换状态后保留了旧页码")
        path = self.root / "orders.py"
        fixed = path.read_bytes()
        path.write_bytes(fixed.replace(b"    if previous != status:\n        number = 1\n", b""))
        case = "OrderTests.test_page"
        red = self.execute(case, "bc30c94", 1)
        path.write_bytes(fixed)
        green = self.execute(case, REVISION, 0)
        self.assertNotEqual(red["evidenceId"], green["evidenceId"])
        for run in (red, green):
            entry = evidence.require_evidence(self.task, run["evidenceId"], expected_revision=run["revision"])
            payload = long_task.storage.read_json(self.task / entry["command_result_ref"])
            self.assertEqual(run["exitCode"], payload["exit_code"])
            self.assertIn(case, payload["command"])
            if run is red:
                self.assertIn("AssertionError", payload["output"])
        print("ORD-PAGE", red["evidenceId"], "exit=1", green["evidenceId"], "exit=0")

    def test_payment_depends_on_orders_and_stops_if_missing(self):
        self.start("-f", "订单联动支付", "--classification", "new-requirement",
                   "--changed-scope", "module:orders", "--changed-scope", "module:payment")
        directory = self.root / "modules"
        directory.mkdir()
        profile = dict(schemaVersion=1, roots=["modules"], requiredArtifactIds=["ORD", "PAY"])
        upstream = None
        for key in profile["requiredArtifactIds"]:
            source = directory / (key + ".md")
            source.write_text("订单状态" if key == "ORD" else "只处理已付款订单", encoding="utf-8")
            deps = [] if upstream is None else [dict(artifactId="ORD", kind="consumes", revision="R1",
                                                contentDigest=upstream["contentDigest"])]
            spec = dict(artifactId=key, artifactType="model", revision="R1", category="WORKING_SOURCE",
                lifecycleBinding=dict(task=self.task.name, phase=self.phase, iteration="ITERATION-1"),
                inputs=[dict(path="modules/" + source.name)], dependencies=deps)
            (directory / (key + ".artifact.json")).write_text(json.dumps(spec), encoding="utf-8")
            upstream = identity(spec, self.root)["artifact"]
        observed = discover_artifacts(self.root, profile, changed="ORD")
        self.assertEqual("PASSED", observed["status"], observed)
        self.assertEqual(["ORD", "PAY"], observed["analysis"]["impact"][-1]["path"])
        (directory / "ORD.artifact.json").unlink()
        missing = discover_artifacts(self.root, profile, changed="ORD")
        self.assertEqual("UNKNOWN", missing["status"])
        self.assertIn(("PAY", "ORD", "DEPENDENCY_TARGET_MISSING"),
                      [(d.get("artifactId"), d.get("target"), d["code"]) for d in missing["diagnostics"]])

    def test_changed_criterion_retains_unaffected_review_and_test_history(self):
        sources = [requirement_doc.TraceSource(f"TR-ORD-{i}", "ORD-F01", (f"RULE-{i}",),
            (f"AC-ORD-{i}",), (), (), (), (), "COVERED", source_digest=f"original-{i}") for i in (1, 2)]
        options = dict(source_path="requirement.md", names={"ORD-F01": "订单列表按状态筛选"}, requirement_id="ORD")
        items, _ = requirement_doc.merge_traceability([], sources, **options)
        for i, item in enumerate(items, 1):
            item.update(test_case_ids=[f"CASE-{i}"], verified_by_agents=["TestEvidenceReviewAgent"],
                        verification_evidence_ids=[f"EVD-{i:06d}"])
        sources[1] = replace(sources[1], source_digest="changed-page-size")
        changed, report = requirement_doc.merge_traceability(items, sources, **options)
        self.assertEqual(["TR-ORD-2"], report["stale"])
        self.assertEqual(items[0], changed[0])
        self.assertEqual("STALE", changed[1]["status"])
        for field in ("test_case_ids", "verified_by_agents", "verification_evidence_ids"):
            self.assertEqual(items[1][field], changed[1][field])


class ScopeChange(MatrixFixture):
    def test_reclassify_requires_boundary_and_retires_old_skips(self):
        reason = "订单筛选还要修改公共接口"
        args = dict(agent=AGENT, classification="requirement-change", reason=reason)
        before = digest(self.task_dir / "task_events.jsonl")
        with self.assertRaisesRegex(request_intake.RequestIntakeError, "confirmation-ref"):
            request_intake.reclassify_task(self.task_dir, **args)
        self.assertEqual(before, digest(self.task_dir / "task_events.jsonl"))
        code, result, _, err = run_wk(["confirm", "-g", AGENT, "--task-dir", str(self.task_dir),
            "--reopen-from", "requirement_confirmation", "--changed-phase", "development",
            "--source-revision", "RI-R01", "--reason", reason, "--apply"])
        self.assertEqual(0, code, err)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = request_intake.main(["reclassify", "-g", AGENT, "--task-dir", str(self.task_dir),
                "--classification", "requirement-change", "--reason", reason, "--api-contract-impact",
                "CHANGED", "--confirmation-ref", result["requestFingerprint"], "--json"])
        self.assertEqual(0, code)
        changed = json.loads(output.getvalue())
        self.assertFalse(changed["skippedPhases"])
        self.assertEqual("requirement_confirmation", long_task.runtime_state(self.task_dir)["current_phase"])
        self.assertEqual("HIGH_RISK", changed["governanceRecommendation"]["profile"])
        self.assertEqual([], long_task.validate_task(self.task_dir)[0])
