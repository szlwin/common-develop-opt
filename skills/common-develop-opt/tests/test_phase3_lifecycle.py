"""Exercise order filtering, scope changes and evidence through production APIs."""
from __future__ import annotations

import argparse
import contextlib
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
from document_core import acceptance, evidence, requirement_doc, storage
from publish_candidate import recover_publish
from runtime import long_task, request_intake
from runtime._long_task.command_evidence import run_and_register

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "order_filter"
REVISION = "108b7e8c9587c5d05f3c5792084bb1c019c9182d"


ORDER_CASES = ("OrderTests.test_filter", "OrderTests.test_page OrderTests.test_toggle", "OrderTests.test_page")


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

    def order_traces(self, existing):
        lines = (self.root / "requirement.md").read_text(encoding="utf-8").splitlines()
        sources = []
        for i in (1, 2):
            key = f"AC-ORD-{i}"
            line, = [line for line in lines if line.startswith("- " + key)]
            sources.append(requirement_doc.TraceSource(f"TR-ORD-{i}", "ORD-F01", (), (key,), (), (), (), (),
                "PENDING", source_digest=hashlib.sha256(line.encode()).hexdigest()))
        return requirement_doc.merge_traceability(existing, sources, source_path="requirement.md",
            names={"ORD-F01": lines[0].strip("# ")}, requirement_id="ORD")

    def configure_order_plan(self):
        # Supply the sample project's static inputs before the first attempt.
        plan = storage.read_json(storage.path(self.task, "plan"))
        task, = plan["tasks"]
        self.traces, _ = self.order_traces([])
        task["acceptance_trace_ids"] = [trace["id"] for trace in self.traces]
        task["validation_commands"].extend(self.commands[case] for case in ORDER_CASES[:2])
        for trace, case in zip(self.traces, ORDER_CASES):
            trace.update(plan_task_ids=[task["id"]], test_case_ids=case.split())
        storage.write_json(storage.path(self.task, "traceability"), {"schema_version": 1, "items": self.traces})
        storage.write_json(storage.path(self.task, "plan"), plan)

    def start(self, *flags, order=False, modules=False):
        code, task, _, err = run_wk(["start", "--doc-root", str(self.root / "project_doc"),
            "--version", "V_TEST", *flags, "--apply"])
        self.assertEqual(0, code, err)
        self.task = Path(task["taskDir"])
        python = f'"{sys.executable}"' if os.name == "nt" else shlex.quote(sys.executable)
        self.commands = {case: f"{python} -B check_orders.py {case}" for case in ORDER_CASES}
        if order:
            self.configure_order_plan()
        elif "-b" in flags:
            plan = storage.read_json(storage.path(self.task, "plan"))
            plan["tasks"][0]["validation_commands"].append(self.commands[ORDER_CASES[2]])
            storage.write_json(storage.path(self.task, "plan"), plan)
        if modules:
            plan = storage.read_json(storage.path(self.task, "plan"))
            entry, = plan["tasks"]
            plan["tasks"] = [dict(entry, id=key, logical_task_id=key, feature_id=f"{key}-F01",
                title=title, depends_on=deps) for key, title, deps in (
                    ("ORD", "订单模块提供订单状态", []), ("PAY", "支付模块消费订单状态", ["ORD"]))]
            storage.write_json(storage.path(self.task, "plan"), plan)
            self.owner = entry["owner_agent"]
            self.phase = entry["phase"]
            return
        code, begin, _, err = run_wk(["begin", "--task-dir", str(self.task)])
        self.assertEqual(0, code, err)
        self.owner = begin["requiredAgent"]
        self.phase = begin["currentPhase"]
        code, started, _, err = run_wk(["begin", "-g", self.owner, "--task-dir", str(self.task),
                                        "--task-id", begin["taskId"], "--apply"])
        self.assertEqual(0, code, err)
        self.attempt = started["attempt"]["attemptId"]

    def execute(self, case, revision, expected):
        task, = long_task.runtime_tasks(self.task)
        result = run_and_register(self.task, agent=self.owner, command=self.commands[case],
            revision=revision, phase=self.phase, cwd=self.root, mutation_scope="taskFacts",
            timeout=30, scope_refs=[case, f"TR-ORD-{1 if case == ORDER_CASES[0] else 2}"],
            attempt_id=self.attempt, declared_commands=task["validation_commands"])
        self.assertEqual(expected, result["exitCode"], result)
        entry = evidence.require_evidence(self.task, result["evidenceId"], expected_revision=revision,
                                          expected_phase=self.phase)
        self.assertEqual(result["commandResultRef"], entry["command_result_ref"])
        return result

    def prepare_order_review(self):
        self.start("-f", "订单列表按状态筛选", "--classification", "new-requirement", order=True)
        runs = [self.execute(case, REVISION, 0) for case in ORDER_CASES[:2]]
        results = [self.task / run["commandResultRef"] for run in runs]
        ids = [run["evidenceId"] for run in runs]
        task, = long_task.runtime_tasks(self.task)
        with contextlib.redirect_stdout(io.StringIO()):
            long_task.command_finish_attempt(argparse.Namespace(task_dir=self.task, agent=self.owner,
                attempt_id=self.attempt, status="PASSED", output_revision=REVISION, failure_type="",
                failure_reason="", modified_file=[], command_ref=ids, evidence_ref=ids, auto_evidence=True,
                check=task["validation_commands"][0], summary="订单筛选与翻页", next_action="", next_agent=AGENT))
            acceptance.command_ensure_review(argparse.Namespace(task_dir=self.task, agent=AGENT,
                phase=self.phase, revision=""))
        return runs, results, ids

    def publish_order(self):
        runs, results, ids = self.prepare_order_review()
        with contextlib.redirect_stdout(io.StringIO()):
            long_task.command_publish_artifact(argparse.Namespace(task_dir=self.task, agent=self.owner,
                attempt_id=self.attempt, evidence_id=[], open_risk=[], stage_result=""))
        outcome, = long_task.load_task_history(self.task)["outcomes"]
        self.assertEqual(REVISION, outcome["output_revision"])
        self.assertTrue(set(ids).issubset(outcome["evidence_ids"]))
        self.verified = []
        for i, (case, result) in enumerate(zip(ORDER_CASES, runs), 1):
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
            self.verified.append(verified)
        self.assertEqual([], long_task.validate_task(self.task)[0])
        return results

    def seal_order(self):
        results = self.publish_order()
        descriptor = candidate(self.root, results)
        archive, inputs = self.root / "archive.json", self.root / "inputs.json"
        sealed = seal_candidate(self.root, descriptor, archive, inputs)
        self.assertEqual("PASSED", sealed["status"], sealed)
        self.assertEqual("COMMITTED", recover_publish(archive, inputs)["commitState"])
        self.assertEqual(REVISION, sealed["archive"]["revision"])
        self.assertEqual(2, len(sealed["review"]["inputs"]["evidenceFiles"]))
        print("ORD-FILTER", REVISION, "AC-ORD-1 AC-ORD-2", sealed["archive"]["reviewInputDigest"])
        return results, descriptor, sealed

    def test_order_acceptance_and_sealed_inputs(self):
        results, descriptor, sealed = self.seal_order()
        archive, inputs = self.root / "archive.json", self.root / "inputs.json"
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

    def test_archive_order_documents_from_measured_candidate(self):
        from order_archive_fixture import archive_order
        _, descriptor, _ = self.seal_order()
        # In the standard task the real phase Reviewer is still required.
        with self.assertRaisesRegex(ValueError, "collaboration Review"):
            long_task.command_finalize_phase(argparse.Namespace(task_dir=self.task, agent=AGENT))
        snapshots = [(self.root / item["path"], item["sha256"])
                     for group in ("evidenceFiles", "dependencyFiles", "sourceFiles")
                     for item in descriptor[group]]
        before = digest(self.task / "task_events.jsonl")
        archive_order(self, self.root, REVISION, snapshots)
        self.assertEqual(before, digest(self.task / "task_events.jsonl"))

    def test_registered_review_survives_mode_change_before_publication(self):
        from order_archive_fixture import invoke
        from runtime import work_mode
        from runtime._long_task import lifecycle_decision
        self.prepare_order_review()
        doc = self.root / "project_doc"
        path = work_mode.work_path(doc, "V_TEST")
        registered = acceptance.matching_manual_review_assertions(
            acceptance.load_document(self.task), phase=self.phase, revision=REVISION)
        self.assertEqual(2, len(registered))
        for light in (True, False):
            with contextlib.redirect_stdout(io.StringIO()):
                work_mode.apply_mode_transaction(doc, "V_TEST", path, work_mode.WorkMode(lightweight=light),
                                                 sync_tasks=True, agent=AGENT)
            if light:
                invoke(self.task, long_task.command_publish_artifact, self.owner, attempt_id=self.attempt,
                       evidence_id=[], open_risk=[], stage_result="")
            state = long_task.runtime_state(self.task)
            review = state["collaboration_reviews"][self.phase]
            if not light:
                self.assertEqual(["RequirementAnalysisAgent"],
                    long_task.active_phase_reviewers(self.task, state, self.phase, review))
                # Future phases must have an assignee again after closing pair mode.
                self.assertTrue(long_task.expected_required_reviewers("requirement_analysis", state, minimal=False))
            self.assertEqual("REVIEW_PENDING", lifecycle_decision.evaluate(self.task, long_task)["currentState"])
            before = digest(self.task / "task_events.jsonl")
            with self.assertRaisesRegex(ValueError, "collaboration Review"):
                invoke(self.task, long_task.command_finalize_phase)
            self.assertEqual(before, digest(self.task / "task_events.jsonl"))

    def test_no_review_requires_explicit_lightweight_policy_and_no_assignments(self):
        from functools import partial
        from runtime._long_task.phase_policy import lightweight_review_not_requested
        self.start("-f", "订单归档", "--classification", "new-requirement", "-ws")
        with contextlib.redirect_stdout(io.StringIO()):
            long_task.command_sync_work_mode(argparse.Namespace(task_dir=self.task, agent=AGENT))
        state = long_task.runtime_state(self.task)
        review = state["collaboration_reviews"][self.phase]
        omitted = partial(lightweight_review_not_requested, task_dir=self.task, phase=self.phase)
        self.assertTrue(omitted(state, review, []))
        self.assertFalse(omitted(state, review, ["RequirementAnalysisAgent"]))
        self.assertFalse(omitted(dict(state, work_mode={}), review, []))
        self.assertFalse(omitted(dict(state, work_policy={}), review, []))
        for status in ("IN_REVIEW", "BLOCKED", "REWORK"):
            self.assertFalse(omitted(state, dict(review, status=status), []))
        for key in ("additional_reviewers", "required_reviewers", "independent_conclusions"):
            self.assertFalse(omitted(state, dict(review, **{key: ["RequirementAnalysisAgent"]}), []))

    def test_bug_keeps_red_and_green_command_evidence(self):
        self.start("-b", "订单列表切换状态后保留了旧页码")
        path = self.root / "orders.py"
        fixed = path.read_bytes()
        path.write_bytes(fixed.replace(b"    if previous != status:\n        number = 1\n", b""))
        self.assertEqual("a00901521aadf3a7acfc0b221b7bfab456ed9284ba82f21400ae42be511d396b", digest(path))
        case = "OrderTests.test_page"
        red = self.execute(case, "bc30c94aec60199822b5e9b6ac00964a520ad86c", 1)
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
                   "--changed-scope", "module:orders", "--changed-scope", "module:payment", modules=True)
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

        tasks = long_task.runtime_tasks(self.task)
        self.assertEqual([("ORD-F01", []), ("PAY-F01", ["ORD"])],
                         [(t["feature_id"], t["depends_on"]) for t in tasks])
        before = digest(self.task / "task_events.jsonl")
        with self.assertRaisesRegex(ValueError, "dependencies are not complete: .*ORD="):
            long_task.command_start_attempt(argparse.Namespace(task_dir=self.task, task_id="PAY",
                agent=self.owner, input_revision="", summary="支付", next_action=""))
        self.assertEqual(before, digest(self.task / "task_events.jsonl"))
        self.assertFalse(long_task.load_task_history(self.task)["attempts"])

    def test_changed_criterion_retains_unaffected_review_and_test_history(self):
        self.seal_order()
        items = self.traces
        for item, verified in zip(items, self.verified):
            item.update(status="COVERED", verified_by_agents=[verified["verified_by_agent"]],
                        verification_evidence_ids=verified["evidence_ids"])
        path = self.root / "requirement.md"
        path.write_text(path.read_text(encoding="utf-8").replace("条件不变时保留页码", "条件不变时也返回首页"),
                        encoding="utf-8")
        changed, report = self.order_traces(items)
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
