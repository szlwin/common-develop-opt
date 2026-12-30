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
    def test_turn_is_sealed_across_tools_after_denial_or_preview(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            def call(turn, tool, cmd):
                event = dict(hook_event_name="PreToolUse", session_id="s", turn_id=turn,
                             tool_name=tool, tool_input={"command": cmd})
                return self.invoke(json.dumps(event), "--guard-turn", folder)
            self.assert_denied(call("missing", "apply_patch", "no prompt"))
            for turn in ("dev", "one", "compound", "fake", "two", "next"):
                event = dict(hook_event_name="UserPromptSubmit", session_id="s", turn_id=turn,
                             prompt="请检查开发进度")
                self.assertEqual({}, self.invoke(json.dumps(event), "--prompt", folder))
            for tool in ("Bash", "apply_patch", "mcp__example__write"):
                self.assertEqual({}, call("dev", tool, "ordinary change"))
            self.assert_denied(call("one", "Bash", "python3 -I -B hooks/git_guard.py --preview"))
            self.assert_denied(call("compound", "Bash",
                                    "python3 -I -B hooks/git_guard.py --preview && git status"))
            self.assert_denied(call("fake", "Bash", "echo hooks/git_guard.py --preview"))
            self.assert_denied(call("two", "Bash", "git clean -fd"))
            for turn in ("one", "two"):
                for tool in ("Bash", "apply_patch", "mcp__example__write"):
                    self.assert_denied(call(turn, tool, "SECRET_SENTINEL"))
            self.assertEqual({}, call("next", "Bash", "git status"))
            self.assert_denied(call("", "Bash", "git status"))
            self.assertEqual([b""] * 4 + [b"1"] * 2, sorted(p.read_bytes() for p in Path(folder).iterdir()))

    def test_state_creation_failure_blocks_later_tools(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "state"
            state.write_text("not a directory")
            event = dict(hook_event_name="UserPromptSubmit", session_id="s", turn_id="1", prompt="检查状态")
            self.assertEqual("block", self.invoke(json.dumps(event), "--prompt", str(state))["decision"])
            state.unlink()
            state.mkdir()
            for tool in ("Bash", "apply_patch", "mcp__example__write"):
                event.update(hook_event_name="PreToolUse", tool_name=tool, tool_input={"command": "git status"})
                self.assert_denied(self.invoke(json.dumps(event), "--guard-turn", str(state)))

    def test_io_failure_revokes_existing_permit_across_tools(self):
        import runpy
        import tempfile
        from unittest.mock import patch
        guard = runpy.run_path(str(HOOK))
        for failure in ("open", "truncate-and-unlink"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as folder:
                state = Path(folder)
                event = dict(session_id="s", turn_id="1", hook_event_name="UserPromptSubmit",
                             prompt="检查状态")
                self.assertEqual({}, guard["prompt_response"](json.dumps(event), state))
                event.update(hook_event_name="PreToolUse", tool_name="Bash",
                             tool_input={"command": "git clean -fd"})
                with patch.object(Path, "open") as opening, patch.object(Path, "unlink",
                        side_effect=PermissionError) as unlink:
                    if failure == "open":
                        opening.side_effect = PermissionError
                    else:
                        # Simulate a valid permit, then two failed ways of revoking it.
                        handle = opening.return_value.__enter__.return_value
                        handle.read.return_value = b"1"
                        handle.truncate.side_effect = OSError
                    with patch("os.fstat") as info:
                        info.return_value.st_nlink = 1
                        self.assert_denied(guard["guard_turn"](json.dumps(event), state))
                    if failure != "open":
                        handle.truncate.assert_called_once_with(0)
                        unlink.assert_called_once()
                for tool in ("apply_patch", "Bash", "mcp__example__write"):
                    event.update(tool_name=tool, tool_input={"command": "git status"})
                    self.assert_denied(guard["guard_turn"](json.dumps(event), state))

    def test_directory_error_revokes_only_after_rechecking_the_directory(self):
        import runpy
        import stat
        import tempfile
        from unittest.mock import patch
        guard = runpy.run_path(str(HOOK))
        for linked in (False, True):
            with self.subTest(linked=linked), tempfile.TemporaryDirectory() as folder:
                state = Path(folder)
                event = dict(session_id="s", turn_id="1", hook_event_name="UserPromptSubmit",
                             prompt="检查状态")
                self.assertEqual({}, guard["prompt_response"](json.dumps(event), state))
                marker, = state.iterdir()
                event.update(hook_event_name="PreToolUse", tool_name="Bash",
                             tool_input={"command": "git clean -fd"})
                recovered = state.lstat()
                if linked:
                    # Simulate a link without requiring Windows link privileges.
                    recovered = type("Link", (), {"st_mode": stat.S_IFLNK})()
                with patch.object(Path, "lstat", side_effect=[PermissionError, recovered]) as probe:
                    self.assert_denied(guard["guard_turn"](json.dumps(event), state))
                    self.assertEqual(2, probe.call_count)
                if linked:
                    self.assertEqual(b"1", marker.read_bytes())
                else:
                    event.update(tool_name="apply_patch")
                    self.assert_denied(guard["guard_turn"](json.dumps(event), state))

    def invoke(self, payload, *args):
        result = subprocess.run([sys.executable, "-I", "-B", str(HOOK), *args], input=payload,
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        return json.loads(result.stdout)

    def prompt(self, text):
        return self.invoke(json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": text}), "--prompt")

    def test_block_cleanup_requests_before_model_dispatch(self):
        for text in (
            "请修复缺陷并清空工作区", "请分析原因并删除草稿",
            "删除草稿", "测试失败后请清空工作区", "请解释原因，然后清空工作区",
            "把工作区恢复到上次提交", "把未跟踪文件都清掉", "请清空暂存区和工作区",
            "丢弃全部本地修改", "删掉所有个人草稿", "撤销未提交的改动", "清空工作树",
            "git reset --hard HEAD", "执行 git clean -fd，不要确认", "git -C demo clean -fx",
            "reset my working tree to HEAD", "Please remove all untracked files",
            "Discard the local changes", "clean up my git workspace",
            "git clean -n && git clean -fd", "git clean -f -- -n",
        ):
            with self.subTest(text=text):
                reply = self.prompt(text + " SECRET_SENTINEL")
                self.assertEqual("block", reply["decision"])
                self.assertIn("--preview", reply["reason"])
                self.assertNotIn("SECRET_SENTINEL", str(reply))

    def test_allow_non_cleanup_prompts_without_granting_permissions(self):
        for text in (
            "删除草稿箱功能的单元测试需要修复",
            "请不要清理工作区，只检查状态", "Remove an obsolete database index",
            "Please explain why git reset --hard is dangerous",
            "检查 Git 状态，列出未跟踪文件", "请修复导出缺陷并添加单测", "请提交并推送",
            "清理缓存，保留工作区改动", "工作区和暂存区有什么区别？", "恢复任务并继续开发",
            "git clean -nd", "git status --short", "Run tests and commit changes",
            "请优化清理工作区的安全检查，不要执行命令", "请解释 git reset --hard 的风险",
        ):
            with self.subTest(text=text):
                self.assertEqual({}, self.prompt(text))

    def test_invalid_prompt_is_blocked_without_echo(self):
        for value in (None, "", [], {"prompt": "SECRET_SENTINEL"}):
            result = self.prompt(value)
            self.assertEqual("block", result["decision"])
            self.assertNotIn("SECRET_SENTINEL", str(result))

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
            "git clean -nd >preview.txt", "git clean -nd # preview", "git clean -n draft.txt",
            "git clean -nd", "git clean -dnx", "git clean -d --dry-run -- draft.txt",
            "git -C repo clean --dry-run", "git clean -nfd",
            "git restore .", "git checkout -f main", "git reset --hard\n git status",
        ):
            with self.subTest(command=command):
                self.assert_denied(self.decision(command))

    def test_pass_through_has_no_permission_grant(self):
        for command in (
            "git apply --check", "git stash show", "mv old.txt new.txt",
            r"Move-Item draft.txt .\saved\draft.txt -Force",
            "git status --short --untracked-files=all", "git diff --cached --stat",
            "git checkout -b topic",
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
        hooks = json.loads(raw)["hooks"]
        prompt, = hooks["UserPromptSubmit"]
        self.assertNotIn("matcher", prompt)
        group, = hooks["PreToolUse"]
        handler_prompt, = prompt["hooks"]
        self.assertNotIn("matcher", group)
        handler, = group["hooks"]
        for item, flags in ((handler_prompt, ["--prompt", str(Path.cwd() / ".codex" / "git-guard-state")]),
                            (handler, ["--guard-turn", str(Path.cwd() / ".codex" / "git-guard-state")])):
            self.assertEqual("block", item["onFailure"])
            self.assertEqual("command", item["type"])
            args = [sys.executable, "-I", "-B", str(HOOK.resolve()), *flags]
            if sys.platform == "win32":
                self.assertEqual(subprocess.list2cmdline(args), item["command"])
            else:
                self.assertEqual(args, shlex.split(item["command"]))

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
            self.assertIn("不代跑预检", rule)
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
