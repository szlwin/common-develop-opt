"""Inspect shell text without executing it. --preview runs only fixed Git queries."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


REASON = ("无法确认命令安全，已拦截。请先用 git status --short "
          "--untracked-files=all 核对范围，仅预览并说明保留方案。不要重试或改用其他删除命令。切换分支请用 git switch。")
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
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": REASON}}


def hook_config() -> dict:
    """Print a local configuration fragment. Never modify the host configuration."""
    args = [sys.executable, "-I", "-B", str(Path(__file__).resolve())]
    command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
    return {"hooks": {"PreToolUse": [{"matcher": "^Bash$", "hooks": [
        {"type": "command", "command": command, "timeout": 10}
    ]}]}}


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
    elif len(sys.argv) > 1:
        sys.exit(2)
    else:
        print(json.dumps(response(sys.stdin.buffer.read())))
