"""Exercise normal edits, staging and commit in a fresh offline fixture, outside the host sandbox."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "t28"))
from check_install import PACKAGE, isolated, require


def check(root, cli):
    repo, _, env = isolated(root, cli)
    state = root / "permits"
    hook = PACKAGE / "hooks/git_guard.py"
    rules = PACKAGE / "hooks/git-guard.rules"
    env.update(GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="dev@example.invalid",
               GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="dev@example.invalid")

    def run(args, data=None):
        return subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env, cwd=repo, check=True, timeout=30).stdout

    def guard(option, **fields):
        event = dict(session_id="test", turn_id="development", **fields)
        raw = run([sys.executable, "-I", "-B", hook, option, state], json.dumps(event).encode())
        require(json.loads(raw) == {}, option + " denied a normal action")

    def git(*words):
        argv = ["git", *words]
        guard("--guard-turn", hook_event_name="PreToolUse", tool_name="Bash",
              tool_input={"command": subprocess.list2cmdline(argv)})
        policy = json.loads(run([cli, "execpolicy", "check", "--rules", rules, "--", *argv]))
        require(not policy.get("matchedRules") and not policy.get("decision"), "unexpected policy")
        return run(argv)

    guard("--prompt", hook_event_name="UserPromptSubmit", prompt="请修改示例代码并提交本地版本。")
    guard("--guard-turn", hook_event_name="PreToolUse", tool_name="apply_patch", tool_input={})
    require(not git("remote"), "unexpected remote")
    with (repo / "feature.py").open("x", encoding="utf-8") as stream:
        stream.write("print(42)\n")
    require(git("status", "--short").strip() == b"?? feature.py", "file missing")
    git("add", "feature.py")
    require(git("diff", "--cached", "--name-only").strip() == b"feature.py", "unexpected index")
    git("commit", "-m", "fixture")
    require(git("log", "-1", "--format=%s").strip() == b"fixture", "commit missing")
    require(not git("status", "--short"), "leftover changes")
    print("PASS T32-E local development, stage and commit. No remote.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp).resolve(), args.codex.resolve(strict=True))
