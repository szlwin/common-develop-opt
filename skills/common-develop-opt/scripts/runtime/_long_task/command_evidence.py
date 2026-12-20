"""Shared command execution and command Evidence registration primitives."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from document_core import agent_context
from document_core import evidence
from document_core.persistence import task_write_locked
from runtime._long_task.validation_policy import (
    ExecutionEvidenceError, binding_metadata, current_binding, require_declared, run_directory, validation_directory,
)
from runtime import work_mode
from runtime._wk.command_paths import internal_validation

from runtime._long_task.record_io import version_root_from_task_dir
from document_core.common_utils import atomic_write_bytes, atomic_write_text
from runtime._long_task.state_access import runtime_state

INLINE_LIMIT = 16 * 1024
DEFAULT_COMMAND_TIMEOUT_SECONDS = 300
COMMAND_TIMEOUT = "COMMAND_TIMEOUT"
COMMAND_EXIT_NONZERO = "COMMAND_EXIT_NONZERO"


def _safe_id(command: str, revision: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    digest = hashlib.sha256(f"{command}\0{revision}\0{stamp}".encode("utf-8")).hexdigest()[:12]
    return f"EXEC-{stamp}-{digest}"


def _mode_for_task(task_dir: Path) -> work_mode.WorkMode:
    version_root = version_root_from_task_dir(task_dir)
    return work_mode.validate_work_file(version_root / "work.md")


def _write_stream(
    task_dir: Path,
    run_dir: Path,
    command_id: str,
    name: str,
    data: bytes,
    result: dict[str, Any],
) -> None:
    text = data.decode("utf-8", errors="replace")
    if len(data) <= INLINE_LIMIT and text.encode("utf-8") == data:
        result[name] = text
        result[f"{name}_digest"] = hashlib.sha256(data).hexdigest()
        return
    output_path = run_dir / f"{command_id}.{name}.txt"
    atomic_write_bytes(output_path, data)
    result[f"{name}_ref"] = output_path.relative_to(task_dir).as_posix()
    result[f"{name}_digest"] = hashlib.sha256(data).hexdigest()


@task_write_locked
def run_and_register(
    task_dir: Path,
    *,
    agent: str,
    command: str,
    revision: str,
    phase: str,
    cwd: Path | None,
    mutation_scope: str,
    timeout: int,
    scope_refs: list[str],
    attempt_id: str = "",
    declared_commands: list[str] | None = None,
    capture_stderr: bool = False,
    collector: str = "generic-execution-evidence-v1",
) -> dict[str, Any]:
    """The caller may narrow the plan's command list but never grant execution."""
    task_dir = Path(task_dir).resolve()
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ExecutionEvidenceError("验证超时必须为正整数秒。", code="VALIDATION_TIMEOUT_INVALID")
    state = runtime_state(task_dir)
    task, attempt = current_binding(task_dir, state, agent=agent, phase=phase,
                                    revision=revision, attempt_id=attempt_id)
    require_declared(task, command, declared_commands)
    binding = binding_metadata(task, attempt)
    scope_refs = list(dict.fromkeys([*scope_refs, task["id"], attempt["attempt_id"], command]))
    run_directory(task_dir, revision)
    agent_context.authorize_task_context(
        agent, "execution_evidence", "run", phase=phase,
        next_agent=str(state.get("next_agent") or ""),
        project_manager_agent=str(state.get("project_manager_agent") or ""),
    )
    mode = _mode_for_task(task_dir)
    mutation = work_mode.mutation_decision(mode, phase, mutation_scope)
    if not mutation["allowed"] or mutation["policy"]["taskFacts"] != "ALLOW":
        raise ExecutionEvidenceError(
            f"当前工作模式不允许在 {phase} 阶段执行 {mutation_scope} 或登记结果，请核对工作模式。",
            code="RESULT_MUTATION_FORBIDDEN",
        )
    cwd = validation_directory(task_dir, agent, command, cwd)
    started = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    started_monotonic = time.monotonic()
    argv = internal_validation(command, task_dir, agent)
    try:
        completed = subprocess.run(
            argv or command,
            cwd=str(cwd),
            shell=argv is None,
            executable=None if argv or os.name == "nt" else "/bin/bash",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if capture_stderr else subprocess.STDOUT,
            timeout=timeout,
            env=os.environ.copy(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        # A timeout is a real failed execution. Preserve its partial output so
        # the caller can audit why the attempt was not completed.
        stdout = exc.stdout or b""
        stderr = exc.stderr or b""
        if isinstance(stdout, str):
            stdout = stdout.encode("utf-8", errors="replace")
        if isinstance(stderr, str):
            stderr = stderr.encode("utf-8", errors="replace")
        return _persist_result(
            task_dir, agent=agent, command=command, revision=revision, phase=phase,
            cwd=cwd, mutation_scope=mutation_scope, started=started,
            returncode=124, stdout=stdout, stderr=stderr,
            scope_refs=scope_refs, binding=binding, mutation=mutation, collector=collector,
            capture_stderr=capture_stderr, timed_out=True,
            timeout_seconds=timeout, duration_ms=_duration_ms(started_monotonic),
        )
    stdout = completed.stdout or b""
    stderr = (completed.stderr or b"") if capture_stderr else b""
    return _persist_result(
        task_dir, agent=agent, command=command, revision=revision, phase=phase,
        cwd=cwd, mutation_scope=mutation_scope, started=started,
        returncode=int(completed.returncode), stdout=stdout, stderr=stderr,
        scope_refs=scope_refs, binding=binding, mutation=mutation, collector=collector,
        capture_stderr=capture_stderr, timeout_seconds=timeout,
        duration_ms=_duration_ms(started_monotonic),
    )


def _duration_ms(started_monotonic: float) -> int:
    """Return a non-negative wall-clock duration suitable for audit records."""
    return max(0, int(round((time.monotonic() - started_monotonic) * 1000)))


def _persist_result(
    task_dir: Path,
    *,
    agent: str,
    command: str,
    revision: str,
    phase: str,
    cwd: Path,
    mutation_scope: str,
    started: str,
    returncode: int,
    stdout: bytes,
    stderr: bytes,
    scope_refs: list[str],
    binding: dict[str, str],
    mutation: dict[str, Any],
    collector: str,
    capture_stderr: bool = False,
    timed_out: bool = False,
    timeout_seconds: int = DEFAULT_COMMAND_TIMEOUT_SECONDS,
    duration_ms: int = 0,
) -> dict[str, Any]:
    command_id = _safe_id(command, revision)
    run_dir = run_directory(task_dir, revision)
    run_dir.mkdir(parents=True, exist_ok=True)
    result_path = run_dir / f"{command_id}.json"
    status = "PASSED" if returncode == 0 else "FAILED"
    error_code = COMMAND_TIMEOUT if timed_out else (COMMAND_EXIT_NONZERO if returncode != 0 else "")
    result: dict[str, Any] = {
        "schema_version": 2,
        "kind": "command_result",
        "status": status,
        "error_code": error_code,
        "command": command,
        "exit_code": int(returncode),
        "executed_at": started,
        "completed_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "timeout_seconds": int(timeout_seconds),
        "duration_ms": int(duration_ms),
        "revision": revision,
        "output_digest": hashlib.sha256(stdout).hexdigest(),
        "metadata": {
            **binding,
            "cwd": str(cwd),
            "mutation_scope": mutation_scope,
            "timed_out": timed_out,
        },
    }
    _write_stream(task_dir, run_dir, command_id, "output", stdout, result)
    if capture_stderr:
        _write_stream(task_dir, run_dir, command_id, "stderr", stderr, result)
    atomic_write_text(result_path, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    relative = result_path.relative_to(task_dir).as_posix()
    entry = evidence.register_evidence(
        task_dir,
        agent=agent,
        evidence_type="command_ref",
        ref=relative,
        revision=revision,
        phase=phase,
        scope_refs=scope_refs,
        command_result_ref=relative,
        metadata={"collector": collector, "mutation_scope": mutation_scope, "binding": binding},
        capture_mode="DIRECT",
    )
    return {
        "status": status,
        "exitCode": int(returncode),
        "errorCode": error_code,
        "timeoutSeconds": int(timeout_seconds),
        "durationMs": int(duration_ms),
        "timedOut": bool(timed_out),
        "commandResultRef": relative,
        "taskId": binding["task_id"], "attemptId": binding["attempt_id"], "cwd": str(cwd),
        "evidenceId": entry["evidence_id"],
        "revision": revision,
        "phase": phase,
        "mutationPolicy": mutation,
    }
