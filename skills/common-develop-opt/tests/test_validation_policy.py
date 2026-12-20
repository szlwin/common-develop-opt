"""Execution policy from the public collector through recording and completion."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from attempt_fixture import AttemptFixture
from internal.symlinks import symlink_or_skip
from test_wk_functional import run_wk
from runtime import long_task
from runtime._long_task.command_evidence import ExecutionEvidenceError, run_and_register


class ValidationPolicyTests(AttemptFixture):
    def setUp(self):
        super().setUp()
        self.root = self.doc_root.parent.resolve()
        python = f'"{sys.executable}"' if os.name == "nt" else shlex.quote(sys.executable)
        self.command = f'{python} -c "import os; print(os.getcwd())"'
        self._set_validation_command(self.command)
        self.attempt = self._start()
        self.args = dict(agent="DevelopAgent", command=self.command, phase="development",
                         revision="DEV-R01", mutation_scope="taskFacts", cwd=self.root,
                         timeout=10, scope_refs=[], attempt_id=self.attempt)

    def snapshot(self):
        return {p: p.read_bytes() for p in self.task_dir.rglob("*") if p.is_file() and p.suffix != ".lock"}

    def denied(self, **kwargs):
        before = self.snapshot()
        with patch("runtime._long_task.command_evidence.subprocess.run") as launch:
            with self.assertRaises(ExecutionEvidenceError) as error:
                run_and_register(self.task_dir, **dict(self.args, **kwargs))
            launch.assert_not_called()
        self.assertEqual(before, self.snapshot())
        return error.exception.code

    def test_caller_cannot_grant_itself_extra_commands(self):
        for suffix in (" ", " --extra", " && echo extra", "\necho extra"):
            other = self.command + suffix
            for supplied in (None, [other]):
                with self.subTest(suffix=suffix, supplied=supplied):
                    self.assertEqual("RESULT_COMMAND_NOT_DECLARED",
                                     self.denied(command=other, declared_commands=supplied))

    def test_public_cli_blocks_before_launch_and_explains_recovery(self):
        options = ["run", "-g", "DevelopAgent", "--task-dir", str(self.task_dir), "--phase", "development",
                   "--revision", "DEV-R01", "--mutation-scope", "taskFacts", "--json"]
        script = Path(__file__).resolve().parents[1] / "scripts/execution_evidence.py"
        marker = self.root / "unexpected.txt"
        command = self.command.split(" -c ")[0] + """ -c "open('unexpected.txt','w').close()" """
        before = self.snapshot()
        result = subprocess.run([sys.executable, script, *options, "--command", command],
                                cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertFalse(marker.exists())
        self.assertNotEqual(0, result.returncode)
        error = json.loads(result.stderr)
        self.assertEqual("RESULT_COMMAND_NOT_DECLARED", error["reasonCode"])
        self.assertIn("DEV-1", error["message"])
        self.assertIn("计划", error["message"])
        self.assertEqual(before, self.snapshot())
        # Older callers omit --attempt-id. Only an unambiguous RUNNING attempt can be inferred.
        result = subprocess.run([sys.executable, script, *options, "--command", self.command],
                                cwd=self.task_dir, capture_output=True, encoding="utf-8")
        self.assertEqual(0, result.returncode, result.stderr)
        outcome = json.loads(result.stdout)
        self.assertEqual(self.attempt, outcome["attemptId"])
        self.assertEqual(self.root, Path(outcome["cwd"]))

    def test_identity_revision_and_phase_checked_before_execution(self):
        for change in (dict(attempt_id="old"), dict(phase="testing"), dict(agent="ProjectManagerAgent"),
                       dict(revision=""), dict(revision="../bad"), dict(revision=r"..\bad")):
            with self.subTest(change=change):
                self.denied(**change)
        for invalid in ("CON", "bad?", "bad*", "bad|", 'bad"', "bad\tname"):
            self.assertEqual("RESULT_REVISION_INVALID", self.denied(revision=invalid))
        for invalid in (0, -1, True):
            self.assertEqual("VALIDATION_TIMEOUT_INVALID", self.denied(timeout=invalid))
        self._set_validation_command("")
        self.denied()

    def test_root_and_explicit_module_are_distinct(self):
        folder = self.root / "订单 服务"
        folder.mkdir()
        self.denied(cwd=folder)
        self.denied(cwd=self.root.parent)
        self.denied(cwd=self.root / "missing")
        self.declare(folder.name)
        self.denied(cwd=self.root)
        outcome = run_and_register(self.task_dir, **dict(self.args, cwd=Path(folder.name)))
        result = long_task.command_result_payload(self.task_dir, outcome["commandResultRef"])
        self.assertEqual(folder, Path(result["output"].strip()))
        for field, value in (("task_id", "DEV-1"), ("attempt_id", self.attempt),
                             ("agent", "DevelopAgent"), ("phase", "development")):
            self.assertEqual(value, result["metadata"][field])
        self.assertTrue(result["metadata"]["iteration_id"])

    def declare(self, cwd):
        env = dict(test=dict(command=self.command, cwd=cwd))
        (self.root / "project_env.md").write_text(
            "```json common-develop-capabilities\n" +
            json.dumps(env) + "\n```\n", encoding="utf-8")

    def test_outside_symlink_and_invalid_declared_path_never_start(self):
        self.declare("../")
        self.denied()
        with tempfile.TemporaryDirectory() as other:
            link = self.root / "link"
            symlink_or_skip(link, Path(other), target_is_directory=True)
            self.declare("link")
            self.denied(cwd=link)

    def test_failed_attempt_is_not_authorization_for_the_next_one(self):
        outcome = run_and_register(self.task_dir, **self.args)
        args = self._finish_args(self.attempt, "")
        args.auto_evidence = False
        args.status, args.output_revision, args.failure_reason = "FAILED", "", "retry"
        with contextlib.redirect_stdout(io.StringIO()):
            long_task.command_finish_attempt(args)
        self.denied()
        self.denied(attempt_id="")
        fresh = self._start()
        self.denied()
        args = self._finish_args(fresh, "")
        args.auto_evidence = False
        args.command_ref = args.evidence_ref = [outcome["evidenceId"]]
        with self.assertRaises(ValueError):
            long_task.command_finish_attempt(args)
        new_result = run_and_register(self.task_dir, **dict(self.args, attempt_id=fresh))
        args.command_ref = [new_result["evidenceId"]]
        args.evidence_ref = [outcome["evidenceId"], new_result["evidenceId"]]
        with self.assertRaises(ValueError):
            long_task.command_finish_attempt(args)

    def test_supplementary_evidence_does_not_replace_a_required_command_ref(self):
        commands = [self.command, "echo second"]
        self._set_validation_commands(commands)
        ids = [run_and_register(self.task_dir, **dict(self.args, command=c))["evidenceId"] for c in commands]
        args = self._finish_args(self.attempt, "")
        args.auto_evidence = False
        args.command_ref, args.evidence_ref = ids[:1], ids
        before = self.snapshot()
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ExecutionEvidenceError) as caught:
            long_task.command_finish_attempt(args)
        self.assertEqual("RESULT_COMMAND_REF_REQUIRED", caught.exception.code)
        self.assertIn("--command-ref", caught.exception.message)
        self.assertEqual(before, self.snapshot())
        args.command_ref = ids
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, long_task.command_finish_attempt(args))
        self.assertFalse(long_task.validate_task(self.task_dir)[0])

    def test_stale_inputs_and_unsynced_mode(self):
        state = long_task.runtime_state(self.task_dir)
        state["artifact_revisions"]["test_design"]["revision"] = "TEST-R02"
        with patch("runtime._long_task.command_evidence.runtime_state", return_value=state):
            self.assertEqual("RESULT_INPUT_STALE", self.denied())
        work = self.task_dir.parents[1] / "work.md"
        work.write_text(work.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertEqual("VALIDATION_MODE_STALE", self.denied())

    def test_redirected_environment_and_plan_do_not_grant_execution(self):
        with tempfile.TemporaryDirectory() as other:
            source = Path(other) / "environment.md"
            source.write_text("empty", encoding="utf-8")
            env = self.root / "project_env.md"
            symlink_or_skip(env, source)
            self.assertEqual("VALIDATION_CWD_INVALID", self.denied())
            env.unlink()
            plan = long_task.storage.path(self.task_dir, "plan")
            saved = plan.rename(plan.with_suffix(".saved"))
            symlink_or_skip(plan, saved)
            self.assertEqual("VALIDATION_SOURCE_INVALID", self.denied())

    def test_module_preview_matches_finish_and_rejects_ambiguity(self):
        module = self.root / "module"
        module.mkdir()
        self.declare("module")
        options = ["finish", "-g", "DevelopAgent", "--task-dir", str(self.task_dir), "--revision", "DEV-R01"]
        before = self.snapshot()
        preview = run_wk(options)[1]
        self.assertEqual(str(module), preview["validationCwd"])
        self.assertEqual(before, self.snapshot())
        result = run_wk([*options, "--apply"])[1]
        self.assertEqual(str(module), result["validationCwd"])
        self.assertEqual("PASSED", result["validationResults"][0]["status"])
        definitions = {k: dict(command=self.command, cwd=v) for k, v in (("test", "module"), ("build", "."))}
        (self.root / "project_env.md").write_text(
            "```json common-develop-capabilities\n" + json.dumps(definitions) + "\n```\n", encoding="utf-8")
        self.assertEqual("VALIDATION_CWD_AMBIGUOUS", self.denied(cwd=None))
        self.assertEqual(str(module), run_wk([*options, "--cwd", "module"])[1]["validationCwd"])

    def test_unregistered_copy_or_changed_result_cannot_be_promoted(self):
        run = run_and_register(self.task_dir, **self.args)
        original = self.task_dir / run["commandResultRef"]
        def refused(path, reason):
            before = self.snapshot()
            code, payload, out, err = run_wk(["record-result", "-g", "DevelopAgent", "--task-dir", str(self.task_dir),
                "--attempt-id", self.attempt, "--command-id", path.stem, "--result-file", str(path),
                "--phase", "development", "--revision", "DEV-R01"])
            self.assertNotEqual(0, code)
            self.assertIn(reason, out + err)
            self.assertEqual(before, self.snapshot())
        copy = original.with_name("duplicate.json")
        copy.write_bytes(original.read_bytes())
        refused(copy, "RESULT_NOT_COLLECTED")
        foreign = self.root / "other-task.json"
        foreign.write_bytes(original.read_bytes())
        refused(foreign, "RESULT_PATH_INVALID")
        original.write_bytes(original.read_bytes() + b" ")
        refused(original, "RESULT_INTEGRITY_INVALID")

    def test_non_utf8_output_preserves_original_bytes_and_digest(self):
        command = self.command.split(" -c ")[0] + ' -c "import sys;sys.stdout.buffer.write(bytes([255,129]))"'
        self._set_validation_command(command)
        result = run_and_register(self.task_dir, **dict(self.args, command=command))
        record = long_task.command_result_payload(self.task_dir, result["commandResultRef"])
        self.assertEqual(b"\xff\x81", (self.task_dir / record["output_ref"]).read_bytes())

    def test_recording_pins_revision_and_directory(self):
        run = run_and_register(self.task_dir, **self.args)
        path = self.task_dir / run["commandResultRef"]
        args = ["record-result", "-g", "DevelopAgent", "--task-dir", str(self.task_dir),
                "--attempt-id", self.attempt, "--command-id", path.stem, "--result-file", str(path),
                "--phase", "development", "--revision", "DEV-R01"]
        folder = self.root / "another"
        folder.mkdir()
        self.declare("another")
        self.assertNotEqual(0, run_wk(args)[0])
        self.declare(".")
        code, result, _, err = run_wk(args)
        self.assertEqual(0, code, err)
        self.assertEqual(run["evidenceId"], result["evidence"]["evidence_id"])
        self.assertTrue(run_wk(args)[1]["idempotent"])
        self.denied(revision="DEV-R02")


if __name__ == "__main__":
    unittest.main()
