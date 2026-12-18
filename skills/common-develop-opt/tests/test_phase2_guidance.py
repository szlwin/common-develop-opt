"""Check what the operator can safely do after reading the CLI response."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_wk_functional import AGENT, MatrixFixture, run_wk
from runtime import governance_profile
from runtime._core import wk_commands

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/wk.py"


class WorkflowAdviceTests(unittest.TestCase):
    def test_five_pairs(self):
        # Each suggested path has a nearby case that needs broader verification.
        examples = [
            ("订单页错别字", "copy", "simple", {}, "SMALL", "显示"),
            ("公共模板中的标题", "shared-template", "change", {}, "PRODUCT", "模板"),
            ("切换状态后页码没有重置", "module:orders", "bug", {}, "PRODUCT", "复现"),
            ("修复后回填历史订单", "module:orders", "bug", {"persistence": "CHANGED"}, "PRODUCT", "持久化"),
            ("新增订单筛选", "module:orders", "new", {}, "PRODUCT", "需求"),
            ("改一个接口状态值", "module:orders", "new", {"api-contract": "CHANGED"}, "HIGH_RISK", "调用方"),
            ("订单联动支付", "module:orders,module:payment", "new", {}, "PRODUCT", "负责人"),
            ("支付联动订单迁移", "module:orders,module:payment", "new", {"migration": "CHANGED"}, "HIGH_RISK", "迁移"),
            ("订单服务拆分", "architecture", "new", {}, "HIGH_RISK", "架构"),
            ("清理旧队列", "irreversible", "bug", {}, "HIGH_RISK", "不可逆"),
        ]
        for title, scopes, kind, changes, expected, word in examples:
            with self.subTest(title=title), tempfile.TemporaryDirectory() as d:
                args = MatrixFixture.intake_args(Path(d) / "project_doc")
                args[args.index("-f")+1] = title
                if kind == "bug":
                    i = args.index("-f")
                    args[i:i+6] = ["-b", title]
                else:
                    args[args.index("--classification")+1] = {"simple": "simple-optimization",
                        "change": "requirement-change", "new": "new-requirement"}[kind]
                for field, value in changes.items():
                    args[args.index(f"--{field}-impact")+1] = value
                for scope in scopes.split(","):
                    args.extend(["--changed-scope", scope])
                code, preview, _, err = run_wk(args)
                self.assertEqual(0, code, err)
                guide = preview["decisionGuide"]
                profile = preview["governanceProfile"]
                self.assertEqual(expected, profile["profile"])
                self.assertTrue(profile["advisory"])
                self.assertTrue(all(scope in guide["currentFacts"] for scope in scopes.split(",")))
                self.assertIn(word, " ".join(guide[k] for k in ("recommendedChoice", "why", "actualRisk")))
                self.assertIn("确认", guide["actualRisk"])
                self.assertFalse(guide.get("nextCommand"))
                self.assertFalse(any(preview["workMode"].values()))
                self.assertFalse(Path(preview["taskDir"]).exists())
                if changes:
                    self.assertIn("CHANGED", preview["requestIntake"]["impactAssessment"].values())

    def test_missing_facts_and_exploration_never_suggest_shortcuts(self):
        with tempfile.TemporaryDirectory() as d:
            for impact in ({}, {"apiContract": "UNKNOWN"}, {"migration": "CHANGED"}):
                profile = governance_profile.recommend(Path(d), impact_assessment=impact, exploration=True)
                self.assertNotEqual("SMALL", profile["profile"])
                self.assertNotIn("-ws", profile["recommendedMode"])
                self.assertNotIn("-min", profile["recommendedMode"])

    def test_conflicting_scope_cannot_silently_enter_simple_flow(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "pd"
            for scope in ("public-api", "migration", "shared-template", "unknown"):
                code, _, _, err = run_wk([*MatrixFixture.intake_args(root), "--changed-scope", scope, "--apply"])
                self.assertNotEqual(0, code)
                self.assertIn("--classification", err)
                self.assertFalse(root.exists())


class DailyGuidanceTests(MatrixFixture):
    def human(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                              encoding="utf-8", env=dict(os.environ, PYTHONUTF8="1"), timeout=30)

    def test_bad_selector_has_no_fallback_action(self):
        ledger = self.task_dir / "task_events.jsonl"
        before = ledger.read_bytes()
        for mode in ([], ["--apply"]):
            code, value, _, err = run_wk(["begin", "-g", "DevelopAgent", "--task-dir", str(self.task_dir),
                                         "--task-id", "BAD", *mode])
            self.assertEqual(2, code, err)
            self.assertIn("TASK_ID", value["requiredInputs"])
            self.assertIn("wk status", value["message"])
            self.assertIn(AGENT, value["message"])
            self.assertFalse(value["actionPlan"] or value.get("repairPlan") or value.get("recommendedCommand"))
            self.assertEqual(before, ledger.read_bytes())

    def test_multiple_tasks_require_a_choice_and_respect_explicit_selection(self):
        tasks = [{"id": name, "phase": "development", "status": "PENDING", "owner_agent": "DevelopAgent"}
                 for name in ("DEV-1", "DEV-2")]
        decision = {"classification": "EXECUTION_REQUIRED", "currentPhase": "development"}
        with patch.object(wk_commands.long_task, "runtime_tasks", return_value=tasks):
            ambiguous = wk_commands._recommended_from_decision(decision, self.task_dir, AGENT)
            self.assertFalse(ambiguous["recommendedCommand"])
            self.assertEqual(["DEV-1", "DEV-2"], [c["taskId"] for c in ambiguous["taskChoices"]])
            selected = wk_commands._recommended_from_decision(decision, self.task_dir, AGENT, task_id="DEV-2")
            self.assertEqual("DEV-2", selected["taskId"])
            self.assertNotIn("DEV-1", selected["recommendedCommand"])
            self.assertIn("DEV-2", selected["recommendedCommand"])

    def test_missing_plan_explains_owner_and_source_without_fake_command(self):
        (self.task_dir / "task_plan.json").unlink()
        for cmd in ("begin", "status", "progress", "finish"):
            out = self.human(cmd, "--task-dir", str(self.task_dir))
            self.assertIn("任务编号", out.stdout)
            self.assertIn(AGENT, out.stdout)
            self.assertNotIn("{TASK_ID}", out.stdout)
            self.assertNotIn("--apply", out.stdout)

    def test_read_only_handoff_skips_unused_cache_fingerprints(self):
        with patch("runtime._wk.orchestration.source_digests") as digest:
            code, result, _, err = run_wk(["begin", "-g", AGENT, "--task-dir", str(self.task_dir)])
        self.assertEqual(0, code, err)
        digest.assert_not_called()
        self.assertTrue(result["readOnly"])
        self.assertTrue(result["stopConditions"])
        self.assertTrue(result["context"]["allowedCommands"])

    def test_context_cache_rejects_changes_after_validation(self):
        from runtime._wk import context_cache
        profile = "CONTEXT-" + AGENT
        before = context_cache.source_digests(self.task_dir)
        payload = {"allowedCommands": ["wk.begin"]}
        context_cache.save(self.task_dir, "R1", profile, payload, digests=before)
        self.assertEqual(payload, context_cache.load(self.task_dir, "R1", profile)["payload"])
        self.assertIsNone(context_cache.load(self.task_dir, "R2", profile))
        self.assertIsNone(context_cache.load(self.task_dir, "R1", "CONTEXT-DevelopAgent"))
        mode = self.task_dir.parent.parent / "work.md"
        with mode.open("a", encoding="utf-8") as stream:
            stream.write("\n")
        self.assertIsNone(context_cache.load(self.task_dir, "R1", profile))

    def test_first_use_and_resume(self):
        target = ["--task-dir", str(self.task_dir)]
        for cmd in ("status", "begin", "progress"):
            out = self.human(cmd, *target)
            self.assertIn("DevelopAgent", out.stdout)
            self.assertIn("begin", out.stdout)
            self.assertNotIn("long_task.py", out.stdout)
        owner = [*target, "-g", "DevelopAgent"]
        run = self.human("begin", *owner, "--apply")
        self.assertIn("finish", run.stdout)
        ledger = self.task_dir / "task_events.jsonl"
        before = ledger.read_bytes()
        again = self.human("begin", *owner, "--apply")
        self.assertIn("恢复", again.stdout)
        denied = self.human("progress", *owner, "--apply")
        self.assertNotEqual(0, denied.returncode)
        self.assertIn(AGENT, denied.stderr)
        self.assertEqual(before, ledger.read_bytes())

    def test_finish_preview_explains_revision_and_owner_without_looping(self):
        target = ["--task-dir", str(self.task_dir)]
        owner = [*target, "-g", "DevelopAgent"]
        self.assertEqual(0, self.human("begin", *owner, "--apply").returncode)
        ledger = self.task_dir / "task_events.jsonl"
        before = ledger.read_bytes()
        for extra in ([], ["--revision", "DEV-R01"]):
            out = self.human("finish", *owner, *extra)
            self.assertIn("预览", out.stdout)
            self.assertIn("--apply", out.stdout)
            self.assertNotIn("wk.py", out.stdout)
            if not extra:
                self.assertIn("--revision", out.stdout)
        denied = self.human("finish", *target, "-g", AGENT)
        self.assertIn("DevelopAgent", denied.stdout)
        self.assertNotIn("--apply", denied.stdout)
        self.assertEqual(before, ledger.read_bytes())

    def test_missing_impact_and_duplicate_start(self):
        args = self.intake_args(self.root)
        ledger = self.task_dir / "task_events.jsonl"
        before = ledger.read_bytes()
        missing = self.human(*args[:-2], "--apply")
        self.assertIn("--dependency-impact", missing.stderr)
        self.assertIn(AGENT, missing.stderr)
        repeated = self.human(*args, "--apply")
        self.assertIn("wk status", repeated.stderr)
        self.assertEqual(before, ledger.read_bytes())

    def test_declared_risk_survives_handoff(self):
        for scope in ("architecture", "migration", "public-api", "irreversible", "cross-module", "unknown"):
            code, task, _, err = run_wk(["start", "--doc-root", str(self.root), "--version", "V_TEST",
                                        "-b", "修复 " + scope, "--changed-scope", scope, "--apply"])
            self.assertEqual(0, code, err)
            code, result, _, err = run_wk(["begin", "--task-dir", task["taskDir"], "--risk-facts", '{"riskLevel":"LOW"}'])
            self.assertEqual(0, code, err)
            self.assertEqual("FULL", result["validationDepth"])
            if scope != "unknown":
                self.assertEqual("HIGH", result["riskLevel"])
