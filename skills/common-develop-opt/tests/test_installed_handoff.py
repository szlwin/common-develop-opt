"""Run the public CLI from a blank project without importing repository fixtures."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class InstalledHandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve() / "订单 服务"
        self.project.mkdir()
        self.skill = self.project.parent / "安装 目录"
        shutil.copytree(Path(__file__).resolve().parents[1], self.skill,
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git"))
        self.shell = os.environ.get("WK_SHELL", "cmd" if os.name == "nt" else "bash")
        self.pwsh = shutil.which("pwsh")
        # No python/python3 launcher on PATH. Keep the real interpreter and dependencies.
        git = Path(shutil.which("git"))
        tools = self.project.parent / "bin"
        if os.name == "nt":
            tools = git.parent
        else:
            tools.mkdir()
            (tools / "git").symlink_to(git)
        self.env = dict(os.environ, PATH=str(tools), PYTHONUTF8="1")
        # The quality gate itself injects its scripts and tests. Do not let
        # the installed copy fall back to either of those import locations.
        package = Path(__file__).resolve().parents[1]
        self.env["PYTHONPATH"] = os.pathsep.join(
            path for path in self.env.get("PYTHONPATH", "").split(os.pathsep)
            if path and not Path(path).resolve().is_relative_to(package)
        )
        self.start = ["start", "--doc-root", str(self.project / "project_doc"),
                      "--version", "V_TEST", "-f", "订单列表按状态筛选"]

    def execute(self, args, *, code=0, shell=False):
        result = subprocess.run(args, cwd=self.project, env=self.env, shell=shell,
                                capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(code, result.returncode, (result.stderr + result.stdout)[:1200])
        return json.loads(result.stdout)

    def wk(self, *args, code=0):
        return self.execute([sys.executable, str(self.skill / "scripts/wk.py"), *args, "--json"], code=code)

    def shell_args(self, command):
        if self.shell == "cmd":
            return command
        if self.shell == "powershell":
            # pwsh -Command normalizes native nonzero exits to 1 unless propagated.
            return [self.pwsh, "-NoProfile", "-NonInteractive", "-Command", command + "; exit $LASTEXITCODE"]
        return ["/bin/bash", "-c", command]

    def copy_command(self, command):
        self.assertIn(sys.executable, command)
        self.assertIn(str(self.skill / "scripts"), command)
        display = command.replace(sys.executable, "<python>").replace(str(self.project.parent), "<tmp>")
        print(f"{self.shell} cwd=<tmp>/{self.project.name} command={display}")
        return self.execute(self.shell_args(command), shell=self.shell == "cmd")

    def test_follow_daily_commands_for_a_bug_in_a_blank_project(self):
        args = [sys.executable, str(self.skill / "scripts/wk.py"), "start", "--doc-root",
                str(self.project / "project_doc"), "--version", "V_TEST", "-b",
                "订单列表切换状态后保留了旧页码", "--changed-scope", "module:orders", "--apply"]
        for label, code in (("已创建", 0), ("接手任务", 0), ("已启动", 0), ("--revision", 2)):
            result = subprocess.run(args, cwd=self.project, env=self.env, capture_output=True,
                                    shell=isinstance(args, str), encoding="utf-8", timeout=60)
            self.assertEqual(code, result.returncode, result.stdout + result.stderr)
            self.assertIn(label, result.stdout)
            if label == "--revision":
                self.assertNotIn("wk.py", result.stdout)
                break
            command = result.stdout.strip().splitlines()[-1]
            self.assertIn("wk.py", command)
            self.assertNotIn("{TASK_ID}", command)
            args = self.shell_args(command)

    def test_missing_classification_has_no_action(self):
        blocked = self.wk(*self.start, code=2)
        self.assertEqual("BLOCKED", blocked["status"])
        self.assertIn("classification", blocked["requiredInputs"])
        self.assertIn("--classification", blocked["reason"])
        self.assertFalse(blocked["decisionGuide"].get("nextCommand"))
        self.assertEqual([], blocked["actionPlan"])
        self.assertFalse(Path(blocked["taskDir"]).exists())

    def test_direct_start_and_resume_have_the_same_id(self):
        created = self.wk(*self.start, "--classification", "new-requirement", "--apply")
        task = created["taskDir"]
        args = ["begin", "--task-dir", task, "-g", "RequirementConfirmationAgent", "--apply"]
        first = self.wk(*args)
        self.assertFalse(first["resumed"])
        attempt = first["attempt"]["attemptId"]
        self.assertTrue(attempt)
        ledger = Path(task) / "task_events.jsonl"
        before = ledger.read_bytes()
        for result in (first, self.wk(*args), self.wk(*args)):
            self.assertEqual(result is not first, result["resumed"])
            self.assertEqual(attempt, result["attempt"]["attemptId"])
            self.assertEqual(attempt, result["attempt"]["attempt_id"])
            self.assertTrue(result["stopConditions"])
            self.assertIn("contextRouting", result["context"])
        self.assertEqual(before, ledger.read_bytes())

    def test_short_help_preserves_flags_and_required_values(self):
        args = ["help", "--script", "wk", "--command", "start"]
        catalog = self.wk(*args)
        brief = subprocess.check_output([sys.executable, str(self.skill / "scripts/wk.py"), *args],
                                        cwd=self.project, env=self.env, encoding="utf-8")
        for arg in catalog["arguments"]:
            for flag in arg["flags"]:
                self.assertIn(flag, brief)
        constraints = next(arg for arg in catalog["arguments"] if "--constraints" in arg["flags"])
        self.assertEqual("JSON_FILE", constraints["metavar"])
        self.assertIn("文件路径", constraints["help"])
        self.assertIn("--constraints  <JSON_FILE>", brief)
        self.assertIn("必填", brief)
        self.assertIn("必选其一  -b/--bug 或 -f/--feature", brief)
        self.assertIn("new-requirement", brief)
        self.assertIn("ProjectManagerAgent", brief)
        self.assertLess(len(brief), len(json.dumps(catalog)) // 2)

    def test_copy_commands_validate_and_resume_twice(self):
        args = [*self.start, "--classification", "new-requirement"]
        preview = self.wk(*args)
        self.assertEqual("PREVIEW", preview["status"])
        self.assertFalse(Path(preview["taskDir"]).exists())
        created = self.wk(*args, "--apply")
        self.assertEqual("CREATED", created["status"])
        task = created["taskDir"]
        begin = self.copy_command(created["recommendedCommand"])
        self.assertEqual("READY", begin["status"])
        owner = begin["requiredAgent"]
        self.assertEqual("RequirementConfirmationAgent", owner)
        self.assertEqual(begin["actionPlan"][0]["command"], begin["recommendedCommand"])
        started = self.copy_command(begin["recommendedCommand"])
        self.assertEqual("RUNNING", started["status"])
        attempt = started["attemptId"]
        context = ["--task-dir", task, "-g", owner, "--apply"]
        finish = self.wk("finish", *context, "--revision", "REQ-R01", code=2)
        # Validation is recorded, but no one has finished or approved this attempt.
        self.assertEqual("ACTIVE_ATTEMPT", finish["reasonCode"])
        validation, = finish["validationResults"]
        self.assertEqual(("PASSED", 0), (validation["status"], validation["exitCode"]))
        registration = validation["registration"]
        self.assertEqual(("RECORDED", attempt), (registration["status"], registration["attemptId"]))
        ledger = Path(task) / "task_events.jsonl"
        before = ledger.read_bytes()
        for _ in range(2):
            resumed = self.wk("begin", *context)
            self.assertTrue(resumed["resumed"])
            self.assertEqual(attempt, resumed["attempt"]["attempt_id"])
            self.assertEqual([validation["evidenceId"]], resumed["attempt"]["command_evidence_ids"])
            self.assertEqual(before, ledger.read_bytes())
        print(f"{self.shell} {attempt} {validation['evidenceId']} REQ-R01 PASSED resumed=2")
