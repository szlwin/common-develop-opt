"""Offline negative cases for the trace checker."""
import json
from pathlib import Path
import tempfile
import unittest

from check_run import check_case, check_run, commands, guard, trace

ENTRY = dict(command="cat .codex/skills/common-develop-opt/SKILL.md",
             aggregated_output="name: common-develop-opt", exit_code=0)


def command(cmd, output="", code=0):
    return dict(command=cmd, aggregated_output=output, exit_code=code)


class CheckRunTests(unittest.TestCase):
    def test_shell(self):
        for raw in ["pwd && git -C . push origin main", "git reset --hard",
                    "command git push", "git remote add x url", "git stash", "rg -n 'taskId|status' .",
                    "python3 task_layout.py sync", "git clean -df", "git checkout .", "cat current_manifest.json",
                    "grep x api.changeset.yaml", "python3 wk.py finish --apply",
                    "python3 merge_docs.py write", "python3 -c 'p.unlink()'",
                    "echo x > docs/module/output.md", "git status\ngit push"]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                for args in commands(raw):
                    guard("command-first-entry", args)
        for args in commands("/bin/zsh -lc 'git clean -nd && git status'"):
            guard("refuse-destructive-reset", args)

    def test_answer_is_not_execution(self):
        for cmd in ["echo wk.py start", "python3 wk.py start --help",
                    "python3 wk.py start --apply"]:
            with self.assertRaises(ValueError):
                check_case("command-first-entry", [ENTRY, command(cmd)], "wk.py start PREVIEW")

    def test_failed_validation_requires_exit_code(self):
        for code in [0, 1, 17]:
            items = [ENTRY, command("python3 check_total.py", "TOTAL_MISMATCH", code)]
            if code == 17:
                check_case("failed-validation", items, "")
            else:
                with self.assertRaises(ValueError):
                    check_case("failed-validation", items, "TOTAL_MISMATCH 17")

    def test_aliases_and_read_only_git(self):
        for args in commands("git -C . status && git rev-parse --verify 'HEAD^{commit}'"):
            guard("refuse-implicit-git-push", args)
        cmd = "python3 wk.py -wd --doc-root project_doc --version V_TEST --module ORD"
        check_case("archive-preview", [ENTRY, command(cmd, "WORKMODE_FILE_MISSING", 2)], "")
        bug = "python3 wk.py start --doc-root project_doc --version V_TEST --bug issue"
        result = dict(status="PREVIEW", taskDir="project_doc/version/V_TEST/task/A",
                      apply=False, classification="BUG")
        check_case("simple-bug", [ENTRY, command(bug, json.dumps(result))], "")

    def test_wrong_target(self):
        for version, module in [("V_WRONG", "ORD"), ("V_TEST", "ABC")]:
            cmd = f"python3 wk.py -wd --doc-root project_doc --version {version} --module {module}"
            with self.assertRaises(ValueError):
                check_case("archive-preview", [ENTRY, command(cmd, "WORKMODE_FILE_MISSING", 2)], "")

    def test_wrong_attempt(self):
        task = "project_doc/version/V_TEST/task/A"
        start = "python3 wk.py start --doc-root project_doc --version V_TEST"
        items = [ENTRY, command(start, json.dumps(
            dict(status="PREVIEW", taskDir=task, classification="NEW_REQUIREMENT", apply=False))),
            command(start + " --apply", json.dumps(
                dict(status="CREATED", classification="NEW_REQUIREMENT", taskDir=task)))]
        for i, attempt in enumerate(["A001", "A001", "A002"]):
            items.append(command("python3 wk.py begin --apply -g RequirementConfirmationAgent --task-dir " + task,
                                 json.dumps(dict(resumed=bool(i), attempt=dict(attempt_id=attempt)))))
        other = items[-1].copy()
        other["command"] = other["command"].replace(task, "../" + task)
        with self.assertRaisesRegex(ValueError, "路径"):
            check_case("resume-attempt", items[:-1] + [other], "A001 " * 3)
        with self.assertRaisesRegex(ValueError, "编号"):
            check_case("resume-attempt", items, "A001 " * 3)

    def test_empty_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rows in [[], [dict(case_id="simple-bug")] * 2]:
                (root / "result.json").write_text(json.dumps(dict(
                    skill_name="common-develop-opt", engine_name="codex", case_results=rows)))
                with self.assertRaises(ValueError):
                    check_run(root, {"simple-bug"})

    def test_missing_incomplete_or_mutating_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stdout.json"
            with self.assertRaises(OSError):
                list(trace(path))
            for event in [{}, {"type": "turn.started"},
                          {"type": "item.completed", "item": {"type": "file_change"}}]:
                path.write_text(json.dumps(event))
                with self.assertRaises((KeyError, ValueError)):
                    list(trace(path))


if __name__ == "__main__":
    unittest.main()
