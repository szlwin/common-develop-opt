"""Bind generated runtime commands to the currently installed package."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import shlex
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[2]
_PREFIX = re.compile(r"^python3 scripts/([A-Za-z_][A-Za-z0-9_]*\.py)(?=\s|$)")


def render_command(argv: list[str], shell: str = "") -> str:
    shell = shell or os.environ.get("WK_SHELL") or ("cmd" if os.name == "nt" else "bash")
    if shell == "bash":
        return shlex.join(argv)
    if shell == "powershell":
        return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
    if shell == "cmd":
        # list2cmdline handles CRT backslash rules, but not cmd metacharacters.
        def quote(arg: str) -> str:
            if re.search(r"[&|<>()^]", arg) and not re.search(r"[ \t]", arg):
                return '"' + arg + '"'
            return subprocess.list2cmdline([arg])
        return " ".join(map(quote, argv))
    raise ValueError("WK_SHELL must be bash, cmd or powershell")


def bind_command(command: str) -> str:
    # Generated templates use POSIX token quoting internally on every OS.
    match = _PREFIX.match(command)
    if not match:
        return command
    return render_command([sys.executable, str(SCRIPTS / match[1]), *shlex.split(command[match.end():])])


def validation_argv(task_dir: Path, agent: str) -> list[str]:
    return [sys.executable, str(SCRIPTS / "long_task.py"), "validate", "-g", agent,
            "--task-dir", str(task_dir.resolve()), "--json"]


def internal_validation(command: str, task_dir: Path, agent: str) -> list[str] | None:
    # Match only an exact generated declaration. Never parse project shell code.
    argv = validation_argv(task_dir, agent)
    legacy = shlex.join(["python3", *argv[1:]])
    if command == legacy or any(command == render_command(argv, shell)
                                for shell in ("bash", "cmd", "powershell")):
        return argv
    return None


def bind_commands(value: Any, *, instruction: bool = False) -> Any:
    if isinstance(value, list):
        return [bind_commands(item, instruction=instruction) for item in value]
    if isinstance(value, dict):
        return {key: bind_command(item) if isinstance(item, str) and
                (key.endswith("Command") or key == "command" and instruction) else
                bind_commands(item, instruction=key in {"actionPlan", "repairPlan", "nextCommand", "recommendedCommand",
                                                       "actions", "steps", "completedSteps", "failedStep"})
                for key, item in value.items()}
    return value
