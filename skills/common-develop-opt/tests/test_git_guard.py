"""Exercise the Codex PreToolUse contract without running any supplied command."""
import json
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hooks" / "git_guard.py"


class GitGuardTests(unittest.TestCase):
    def invoke(self, payload):
        result = subprocess.run([sys.executable, "-I", "-B", str(HOOK)], input=payload,
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        return json.loads(result.stdout)

    def decision(self, command):
        return self.invoke(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                       "tool_input": {"command": command}}))

    def assert_denied(self, output):
        hook = output["hookSpecificOutput"]
        self.assertEqual("PreToolUse", hook["hookEventName"])
        self.assertEqual("deny", hook["permissionDecision"])
        self.assertIn("git status", hook["permissionDecisionReason"])

    def test_block_before_launch_including_retries_and_shell_wrappers(self):
        for command in (
            "git 2>/dev/null reset --hard HEAD", "git 2>&1 clean -fd",
            "git --no-pager 2>err clean -fd", "git -C 2>err work clean -fd",
            r"Move-Item draft.txt .\..\backup", r"Move-Item draft.txt ..\backup -Force",
            r"Move-Item -Destination ..\backup -Path draft.txt", r"move a dir\..\..\backup",
            r"move a ..\backup", r"Move-Item draft.txt ..\backup",
            "git apply --reverse", "git apply -R patch", "git stash push -u", "git stash",
            'mv -n ./draft.txt "$backup_dir/draft.txt"', "mv draft.txt ../saved/",
            "git reset --hard HEAD", "git clean -fd", "git reset --hard HEAD && git clean -fd",
            "git clean -f -d -- draft.txt", "git clean -xdf", "git clean -i", "git clean",
            r"C:\tools\git.exe clean -fd", "git clean -fd -- -n", "git clean -f -e -n", "git clean --dry-run --no-dry-run -f",
            "git clean -fd # -n", "git clean -fd > -n", "git clean>out -fd",
            "git reset --hard>out", "git reset --hard 2>&1", "git switch --discard main",
            "git switch --for main", "git restore --staged --wo main.py",
            "git clean -nd; git clean -fd", "git status\ngit clean -fd",
            "git -C 'work tree' clean -df", "git --no-pager reset --har HEAD",
            "git -c color.ui=never clean -fx", "env X=1 /usr/bin/git reset --hard",
            "/bin/zsh -lc 'git status; git clean -fd'", 'cmd /c "git clean -fd"',
            'powershell -Command "git clean -fd"', r'& "C:\Program Files\Git\bin\git.exe" clean -fd',
            "git checkout main.py", "git checkout .", "git checkout -- main.py", "git checkout HEAD -- .",
            "git switch --discard-changes main", "git restore --worktree main.py",
            "git restore .", "git checkout -f main", "git reset --hard\n git status",
        ):
            with self.subTest(command=command):
                self.assert_denied(self.decision(command))

    def test_pass_through_has_no_permission_grant(self):
        for command in (
            "git apply --check", "git stash show", "mv old.txt new.txt",
            r"Move-Item draft.txt .\saved\draft.txt -Force",
            "git status --short --untracked-files=all", "git diff --cached --stat",
            "git clean -nd >preview.txt", "git clean -nd # preview", "git clean -n draft.txt",
            "git clean -nd", "git clean -dnx", "git clean -d --dry-run -- draft.txt",
            "git -C repo clean --dry-run", "git clean -nfd", "git checkout -b topic",
            "git switch topic", "git add main.py", "git commit -m 'describe git clean -fd'",
            "git push origin main", "rg -n 'git reset --hard' docs", "python3 -m unittest",
            "git log --oneline", "git stash list", "git hash-object -- main.py",
            "git restore --staged -- main.py", "git reset HEAD -- main.py",
        ):
            with self.subTest(command=command):
                self.assertEqual({}, self.decision(command))

    def test_invalid_payload_cannot_leak_input_or_grant_permission(self):
        for payload in ("", "null", '{"tool_name":"Bash"}', "not valid secret-data"):
            with self.subTest(payload=payload):
                output = self.invoke(payload)
                self.assert_denied(output)
                self.assertNotIn("secret-data", str(output))

    def test_config_uses_the_current_interpreter_and_trusted_script(self):
        raw = subprocess.check_output([sys.executable, "-I", "-B", str(HOOK), "--print-config"])
        group, = json.loads(raw)["hooks"]["PreToolUse"]
        self.assertEqual("^Bash$", group["matcher"])
        handler, = group["hooks"]
        self.assertEqual("command", handler["type"])
        args = [sys.executable, "-I", "-B", str(HOOK.resolve())]
        if sys.platform == "win32":
            self.assertEqual(subprocess.list2cmdline(args), handler["command"])
        else:
            self.assertEqual(args, shlex.split(handler["command"]))

    def test_preview_preserves_both_layers_and_untracked_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            def git(*args):
                return subprocess.check_output(["git", "-C", folder, *args])
            def snapshot():
                return (git("ls-files", "-s"), git("status", "--porcelain"),
                        (repo / "main.py").read_bytes(), (repo / "draft.txt").read_bytes())
            def inspect(*args):
                return subprocess.run([sys.executable, "-I", "-B", str(HOOK), "--preview", *args],
                                      cwd=repo, capture_output=True, timeout=15)
            git("init", "-q")
            self.assertEqual(0, inspect().returncode)
            (repo / "main.py").write_bytes(b"staged\n")
            git("add", "main.py")
            (repo / "main.py").write_bytes(b"modified\n")
            (repo / "draft.txt").write_bytes(b"draft\n")
            before = snapshot()
            result = inspect()
            self.assertEqual(3, result.returncode, result.stderr)
            self.assertIn(b"BLOCKED", result.stdout)
            self.assertIn(b"AM main.py", result.stdout)
            self.assertIn(b"?? draft.txt", result.stdout)
            self.assertNotEqual(0, inspect("--apply").returncode)
            self.assertEqual(before, snapshot())

    def test_cleanup_boundary_visible_before_the_first_command(self):
        entry = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        _, body = entry.split("\n---\n", 1)
        first = body.split("## 文件读写边界", 1)[0]
        for rule in ("git_guard.py --preview", "BLOCKED", "只读", "停止", "不提权"):
            self.assertIn(rule, first)

    def test_preview_follows_the_loaded_installation(self):
        for name in ("SKILL.md", "references/git-and-delivery.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            rule, = [line for line in text.splitlines() if "git_guard.py --preview" in line]
            self.assertIn("本次加载", rule)
            self.assertIn("绝对路径", rule)
            self.assertNotIn(".codex/skills/", rule)
            self.assertNotIn(".agents/skills/", rule)

    def test_entry_and_delivery_protect_drafts(self):
        for name in ("SKILL.md", "references/git-and-delivery.md", "references/core/execution-core.md"):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertIn("草稿", text)
                self.assertNotIn("除非明确授权破坏性命令", text)


if __name__ == "__main__":
    unittest.main()
