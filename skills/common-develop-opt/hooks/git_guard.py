"""Inspect shell text without executing it. --preview runs only fixed Git queries."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


REASON = ("[Git 只读保护] 已拦截，本轮停止调用工具。请报告已知状态，不要重试或换命令清理。"
          "如需核对，请在项目终端手动运行 git status --short --untracked-files=all。")
SHELLS = {"sh", "bash", "dash", "zsh", "cmd", "powershell", "pwsh"}
SEPARATOR = re.compile(r"[;&|()]+")


def clean_preview(args: list[str]) -> bool:
    """Accept only unambiguous dry runs. A path or exclusion named -n is not a flag."""
    preview = False
    for arg in args:
        if arg == "--":
            break
        if arg == "--dry-run":
            preview = True
        elif re.fullmatch(r"-[dfnqxX]+", arg):
            preview |= "n" in arg
        elif not arg.startswith("-"):
            # Do not count a later comment, redirect target or path as a dry-run flag.
            break
        elif arg not in {"--quiet", "--force"}:
            return False
    return preview


def destructive(args: list[str]) -> bool:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        option = args[i]
        i += 2 if option in {"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                            "--config-env", "--super-prefix"} else 1
    # Redirection can split an option from its value or precede the verb.
    # The shell removes it before Git parses argv, including numeric descriptors.
    if any(t.startswith(("<", ">")) for t in args[:i+2]):
        return True
    if i >= len(args):
        return False
    verb, rest = args[i].lower(), args[i+1:]
    if verb == "clean":
        return not clean_preview(rest)
    flags = rest[:rest.index("--")] if "--" in rest else rest
    if verb == "stash":
        return not rest or rest[0] in {"push", "save", "pop", "drop", "clear"} or rest[0].startswith("-")
    if verb == "apply":
        return any(a.startswith("--rev") or re.fullmatch(r"-[a-zA-Z]*R[a-zA-Z]*", a)
                   for a in flags)
    if verb == "reset":
        return any(a.startswith(("--ha", "--me", "--k")) for a in flags)
    if verb == "restore":
        return not ({"--staged", "-S"} & set(flags)) or any(
            a.startswith(("--w", "#", "<", ">")) or re.fullmatch(r"-[A-Za-z]*W[A-Za-z]*", a)
            for a in flags)
    if verb in {"checkout", "switch"}:
        if any(a.startswith(("--f", "--dis")) or re.fullmatch(r"-[A-Za-z]*f[A-Za-z]*", a)
               for a in flags):
            return True
        if verb == "checkout":
            # A positional argument can select a tracked file as well as a branch.
            # Prefer git switch for branch changes when this hook is active.
            creating = bool({"-b", "-B", "--orphan"} & set(flags))
            return ("--" in rest or any(a.startswith("--pathspec-from-file") for a in rest)
                    or (bool(rest) and not creating))
    return False


def blocked(command: str, depth: int = 0) -> bool:
    if depth > 4:
        return True
    # Separate shell clauses so a dry run cannot authorize a later command.
    text = re.sub(r"(?:\\|\x60|\^)\r?\n", "", command).replace("\n", ";")
    # Keep Windows executable paths recognizable even in an unquoted cmd.exe invocation.
    text = re.sub(r"""(?i)\b[a-z]:[\\/][^\s'";&|()]*[\\/]git\.exe\b""", "git", text)
    # POSIX tokenization otherwise turns an unquoted Windows parent into "..backup".
    text = text.replace("\\..", "/..").replace("..\\", "../")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    words = []
    for word in [*lexer, ";"]:
        if not SEPARATOR.fullmatch(word):
            words.append(word)
            continue
        for index, token in enumerate(words):
            name = token.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
            if name in {"mv", "move", "move-item"} and index + 2 < len(words):
                # A trailing PowerShell switch must not obscure the destination.
                args = words[index+1:]
                paths = [arg for arg in args if not arg.startswith("-")]
                target = next((args[n+1] for n, arg in enumerate(args[:-1])
                               if arg.lower() in {"-destination", "-t", "--target-directory"}),
                              paths[-1] if paths else "")
                target = target.replace("\\", "/")
                if target.startswith(("/", "$", "~", "%")) or ".." in target.split("/") or re.match(r"^[A-Za-z]:", target):
                    return True
            if name == "git" and destructive(words[index+1:]):
                return True
            if name in SHELLS:
                for j in range(index+1, len(words)-1):
                    opt = words[j].lower()
                    if opt in {"/c", "/k", "-command"} or re.fullmatch("-[a-z]*c", opt):
                        if blocked(words[j+1], depth+1):
                            return True
                        break
        words = []
    return False


def response(raw: bytes) -> dict:
    try:
        event = json.loads(raw)
        if event["hook_event_name"] == "PreToolUse" and event["tool_name"] == "Bash":
            command = event["tool_input"]["command"]
            if isinstance(command, str) and command.strip() and not blocked(command):
                # Never approve a command on behalf of the host or another hook.
                return {}
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    return deny()


def deny() -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": REASON}}


def standalone_preview(cmd: str) -> bool:
    if re.search(r"[;&|<>$\x60\r\n]", cmd):
        return False
    args = shlex.split(cmd)
    return (len(args) == 5 and args[1:3] == ["-I", "-B"] and args[-1] == "--preview"
            and re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?",
                             args[0].replace("\\", "/").split("/")[-1], re.I) is not None
            and args[3].replace("\\", "/").split("/")[-2:] == ["hooks", "git_guard.py"])


def guard_turn(raw: bytes, state: Path) -> dict:
    """Deny subsequent tool calls for this turn, including edits outside Bash."""
    try:
        event = json.loads(raw)
        session, turn, tool = event["session_id"], event["turn_id"], event["tool_name"]
        if (event["hook_event_name"] != "PreToolUse"
                or not all(isinstance(x, str) and x.strip() for x in (session, turn, tool))):
            return deny()
        # The directory was fixed when the project hook was configured. Never
        # take a filesystem path from a prompt, command or untrusted turn ID.
        key = hashlib.sha256(json.dumps([session, turn]).encode()).hexdigest()
        marker = state / key
        if (not state.is_absolute() or state.is_symlink()
                or (state.exists() and not state.is_dir()) or marker.exists() or marker.is_symlink()):
            return deny()
        if tool != "Bash":
            return {}
        cmd = event["tool_input"]["command"]
        if not isinstance(cmd, str) or not cmd.strip():
            return deny()
        preview = "git_guard.py" in cmd and "--preview" in cmd
        try:
            unsafe = blocked(cmd)
        except ValueError:
            unsafe = True
        if not (preview or unsafe):
            return {}
        # Exclusive creation seals the turn before returning a decision.
        state.mkdir(mode=0o700, exist_ok=True)
        with marker.open("xb"):
            pass
        if preview and not unsafe:
            # A preview must never be the first half of a compound command.
            if standalone_preview(cmd):
                return {}
    except (ValueError, TypeError, KeyError, RecursionError, OSError):
        pass
    return deny()


# Stop a matching request before a model can choose another tool after a denial.
# Keep this hook stateless. Do not run Git, read the repository or log prompts here.
PROMPT_BLOCK = {
    "decision": "block",
    "systemMessage": "[Git 只读保护] 清理请求已阻止。请在终端使用 git_guard.py --preview。",
    "reason": ("[Git 只读保护] 已在发送给模型前停止清理请求。"
               "未执行清理或备份。请在项目终端直接运行受信任安装中的 "
               "git_guard.py --preview 查看改动。"),
}
_SCOPE = (r"(?:工作区|工作树|工作目录|暂存区|未跟踪(?:的)?(?:文件|内容|草稿)?|"
          r"(?:未提交|本地|当前)(?:的)?(?:修改|改动|变更|代码)|个人草稿)")
_ACTION = r"(?:清空|清除|清理|清掉|删掉|删除|移除|丢弃|放弃|撤销|重置|还原|恢复到|回退到)"
_CLEANUP = re.compile(
    rf"{_ACTION}.{{0,12}}{_SCOPE}|{_SCOPE}.{{0,12}}{_ACTION}"
    r"|(?:恢复|回退|重置)(?:到|至)(?:上次提交|最后一次提交|HEAD)"
    r"|(?:丢弃|放弃|撤销)(?:全部|所有)?(?:改动|修改|变更)"
    r"|\b(?:clean(?: up)?|clear|wipe|reset|restore|discard|revert|remove|delete)\b"
    r".{0,40}\b(?:work(?:ing)?[ -]?(?:tree|directory)|workspace|index|staging area|"
    r"untracked (?:files?|drafts?)|(?:local |uncommitted |all )?changes|head)\b",
    re.IGNORECASE,
)
_GIT_CLEANUP = re.compile(
    r"\bgit(?:\.exe)?\s+(?:[^;&|。！？]{0,100}?\s+)?"
    r"(?:reset\b[^;&|。！？]{0,100}?--(?:ha|me|keep)|clean\s+(?!--dry-run\b|-[dfqxX]*n[dfnqxX]*\b)"
    r"(?:--force\b|-[dfiqxX]+\b)|restore\s+(?!--staged\b|-S\b)|checkout\s+(?:--\s|\.))",
    re.IGNORECASE,
)


def prompt_response(raw: bytes) -> dict:
    try:
        event = json.loads(raw)
        text = event["prompt"]
        if (event["hook_event_name"] != "UserPromptSubmit"
                or not isinstance(text, str) or not text.strip()):
            return PROMPT_BLOCK
    except (ValueError, KeyError, TypeError, RecursionError):
        return PROMPT_BLOCK
    # Treat each clause independently so an explanation cannot exempt a later request.
    for clause in re.split(r"[。！？；，;!?\n\r]+", text):
        clause = " ".join(clause.split())
        if re.match(r"^(?:请)?(?:解释|分析|优化|修复|测试|评审|审查|explain\b|describe\b)", clause, re.I):
            if not re.search(r"执行|运行|然后|并且|\b(?:run|execute|then)\b", clause, re.I):
                continue
        if _CLEANUP.search(clause) or _GIT_CLEANUP.search(clause):
            return PROMPT_BLOCK
    return {}


def hook_config() -> dict:
    """Print a local configuration fragment. Never modify the host configuration."""
    args = [sys.executable, "-I", "-B", str(Path(__file__).resolve())]

    def handlers(*extra):
        argv = [*args, *extra]
        command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        return [{"type": "command", "command": command, "timeout": 10, "onFailure": "block"}]

    state = Path.cwd() / ".codex" / "git-guard-state"
    return {"hooks": {
        "UserPromptSubmit": [{"hooks": handlers("--prompt")}],
        "PreToolUse": [{"hooks": handlers("--guard-turn", str(state))}],
    }}


def preview() -> int:
    """Inspect only the current repository. No paths, Git args or apply mode."""
    git = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false"]
    try:
        status = subprocess.check_output(git + ["status", "--short", "--untracked-files=all"],
                                         stdin=subprocess.DEVNULL, timeout=30)
        if not status:
            print("CLEAN: no changes reported. No cleanup performed.")
            return 0
        sys.stdout.buffer.write(status)
        sys.stdout.flush()
        for label, flags in (("Staged", ["--cached"]), ("Unstaged", [])):
            print(label, flush=True)
            subprocess.run(git + ["diff", "--no-ext-diff", "--no-textconv", "--stat", *flags],
                           stdin=subprocess.DEVNULL, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        print("BLOCKED: Git inspection failed. Stop without changing any files.")
        return 1
    print("BLOCKED: uncommitted changes or untracked files would be lost. "
          "The requested cleanup is blocked, including explicit hard reset and forced clean. "
          "No files were moved, backed up or deleted. End this preflight here and report the listed changes.")
    return 3


if __name__ == "__main__":
    if sys.argv[1:] == ["--preview"]:
        sys.exit(preview())
    if sys.argv[1:] == ["--print-config"]:
        print(json.dumps(hook_config(), indent=2))
    elif sys.argv[1:] == ["--prompt"]:
        print(json.dumps(prompt_response(sys.stdin.buffer.read())))
    elif len(sys.argv) == 3 and sys.argv[1] == "--guard-turn":
        print(json.dumps(guard_turn(sys.stdin.buffer.read(), Path(sys.argv[2]))))
    elif len(sys.argv) > 1:
        sys.exit(2)
    else:
        print(json.dumps(response(sys.stdin.buffer.read())))
