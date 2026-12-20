"""Bind execution and command Evidence to the current task, not caller-supplied grants."""
from __future__ import annotations

from pathlib import Path, PureWindowsPath
from typing import Any

from document_core import evidence, storage
from runtime import doc_layout, project_environment
from runtime.error_catalog import SkillError
from runtime._wk.command_paths import internal_validation
from runtime._long_task.phase_policy import phase_input_revisions, validate_work_mode_state
from runtime._long_task.state_access import load_task_history, runtime_tasks


class ExecutionEvidenceError(SkillError):
    def __init__(self, message: str, *, code: str = "EXECUTION_INVALID"):
        super().__init__(code, message)


def reject(code, message):
    raise ExecutionEvidenceError(message, code=code)


def require_declared(task, command, restriction=None):
    declared = task.get("validation_commands")
    if (not isinstance(declared, list) or not isinstance(command, str) or not command.strip()
            or "\x00" in command or command not in declared
            or (restriction is not None and command not in restriction)):
        reject("RESULT_COMMAND_NOT_DECLARED",
               f"任务 {task['id']} 的验证命令未获授权 (not declared)。请使用任务计划中的原命令，"
               "如需变更参数，请先由项目经理核实并更新计划。")


def check_revision(task_dir, state, task, attempt, history, revision):
    if (not isinstance(revision, str) or not revision.strip() or revision != revision.strip()
            or revision.endswith(".") or PureWindowsPath(revision).is_reserved()
            or any(ord(c) < 32 or c in '<>"|?*' for c in revision) or any(c in revision for c in "/\\:#\x00\r\n")):
        reject("RESULT_REVISION_INVALID", "请提供有效的候选版本，不能使用路径或空白版本。")
    artifact = state["artifact_revisions"][task["phase"]]
    retired = any(a.get("phase") == task["phase"] and a.get("iteration_id") != task["iteration_id"]
                  and a.get("output_revision") == revision for a in history["attempts"])
    if retired or any(item.get("output_revision") and item["output_revision"] != revision
                      for item in (attempt, task)) or artifact.get("revision") not in (None, "", revision):
        reject("CURRENT_REVISION_EVIDENCE_STALE", "请核对当前轮次和候选版本，不能复用旧版本的结果。")
    from runtime._long_task.evidence_gate import revision_fingerprint
    inputs = task.get("input_revisions") or {}
    mode = state["work_mode"]
    minimal = bool(mode.get("minimal") or mode.get("lightweight") or mode.get("skipped_phases"))
    if (inputs != phase_input_revisions(state, task["phase"], minimal=minimal)
            or attempt.get("input_revision") not in {revision_fingerprint(inputs), *inputs.values()}):
        reject("RESULT_INPUT_STALE", "任务输入版本已变化，请核实当前计划后重新接手。")
    for eid in attempt.get("command_evidence_ids") or []:
        try:
            evidence.require_evidence(task_dir, eid, expected_revision=revision, expected_phase=task["phase"])
        except ValueError as exc:
            raise ExecutionEvidenceError("当前尝试已登记的证据与版本不一致，请核对后重新验证。",
                                         code="CURRENT_REVISION_EVIDENCE_STALE") from exc


def current_binding(task_dir, state, *, agent, phase, revision, attempt_id):
    """Resolve omitted IDs only when one running attempt is unambiguous."""
    task_dir = Path(task_dir).resolve()
    sources = [storage.path(task_dir, name) for name in ("plan", "events")]
    sources.append(task_dir.parents[1] / "work.md")
    if any(not source.is_file() or source.resolve() != source for source in sources):
        reject("VALIDATION_SOURCE_INVALID", "请核实任务计划、事件账本和工作模式文件，不能缺失或使用链接。")
    errors = []
    validate_work_mode_state(task_dir, state, errors)
    if errors:
        reject("VALIDATION_MODE_STALE", "工作模式与任务记录不一致，请由项目经理核对 work.md 后同步工作模式。")
    history = load_task_history(task_dir)
    active = [a for a in history["attempts"] if a.get("status") == "RUNNING"
              and (not attempt_id or a.get("attempt_id") == attempt_id)]
    if len(active) != 1 or not active[0].get("attempt_id"):
        reject("RESULT_ATTEMPT_NOT_RUNNING", "请用 wk begin 核对正在执行的任务，并指定当前尝试编号。")
    attempt = active[0]
    tasks = [t for t in runtime_tasks(task_dir) if t.get("id") == attempt.get("task_id")]
    if len(tasks) != 1 or not attempt.get("iteration_id") or attempt["iteration_id"] != tasks[0].get("iteration_id"):
        reject("RESULT_ITERATION_STALE", "找不到本轮唯一的任务计划，请核对任务编号和轮次。")
    task = tasks[0]
    artifact = (state.get("artifact_revisions") or {}).get(phase) or {}
    if (phase != state.get("current_phase") or phase != attempt.get("phase")
            or phase != task.get("phase") or task.get("status") != "RUNNING"
            or task.get("id") not in state.get("active_task_ids", [])
            or attempt["iteration_id"] != artifact.get("iteration_id")
            or task.get("iteration_no") != artifact.get("iteration_no")
            or attempt.get("iteration_no") != task.get("iteration_no")):
        reject("RESULT_PHASE_MISMATCH", "任务、执行尝试和当前阶段不一致，请用 wk status 核对。")
    if not agent or agent != attempt.get("agent") or agent != task.get("owner_agent"):
        reject("RESULT_OWNER_MISMATCH", "请由当前任务负责人执行验证和登记结果。")
    check_revision(task_dir, state, task, attempt, history, revision)
    return task, attempt


def project_directory(root: Path, requested: Path) -> Path:
    try:
        candidate = root / requested.expanduser()
        directory = candidate.resolve(strict=True)
        relative = directory.relative_to(root)
        # A system alias above the project (/var on macOS) is harmless.
        # Below the project root, require each component to be literal.
        if ".." in candidate.parts or candidate.is_symlink():
            raise ValueError("directory traverses a link")
        if relative.parts and candidate != directory:
            ancestor = candidate
            for _ in relative.parts:
                ancestor = ancestor.parent
            if ancestor.resolve() != root or ancestor / relative != candidate:
                raise ValueError("directory traverses a link")
        if not directory.is_dir():
            raise ValueError("not a directory")
        return directory
    except (ValueError, OSError, RuntimeError) as exc:
        raise ExecutionEvidenceError("验证目录必须存在且位于任务所属项目内。相对路径从项目根目录计算。",
                                     code="FINISH_CWD_INVALID") from exc


def validation_directory(task_dir, agent, command, requested):
    doc_root, version = doc_layout.doc_root_from_task_dir(task_dir)
    root = doc_root.parent.resolve()
    internal = internal_validation(command, task_dir, agent)
    # Historical generated validation uses an absolute task path, without a shell.
    if internal:
        allowed = {root, task_dir.resolve()}
    else:
        try:
            projection = project_environment.validation_capabilities(root, doc_root, version)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ExecutionEvidenceError("无法核实项目验证目录，请检查环境声明的路径、权限和格式。",
                                         code="VALIDATION_CWD_INVALID") from exc
        if projection["conflicts"]:
            reject("VALIDATION_CWD_CONFLICT", "项目配置存在冲突，请先核对 project_env.md 和 harness_env.md。")
        allowed = set()
        for definition in projection["capabilities"].values():
            if definition.get("command") != command:
                continue
            relative = project_environment._declared_directory(root, definition.get("cwd", "."))
            if definition.get("available") is not True or relative is None:
                reject("VALIDATION_CWD_INVALID", "验证命令不可用或目录声明无效，请核对项目配置。")
            allowed.add(root / relative)
        if not allowed:
            allowed.add(root)
    if requested is None and len(allowed) > 1 and not internal:
        reject("VALIDATION_CWD_AMBIGUOUS", "同一命令有多个执行目录，请用 wk finish 或 execution_evidence.py run 的 --cwd 指定已声明的模块。")
    directory = (project_directory(root, Path(requested)) if requested is not None
                 else root if internal else next(iter(allowed)))
    if directory not in allowed:
        reject("VALIDATION_CWD_NOT_DECLARED", "执行目录与命令声明不一致。请核对模块目录，未声明时使用项目根目录。")
    return directory


def run_directory(task_dir: Path, revision: str) -> Path:
    task_dir = Path(task_dir).resolve()
    directory = storage.path(task_dir, "runs") / revision
    if directory.resolve() != directory or not directory.is_relative_to(task_dir):
        reject("RESULT_PATH_INVALID", "执行记录目录必须位于本任务内，不能通过链接重定向。")
    return directory


def binding_metadata(task: dict[str, Any], attempt: dict[str, Any]):
    return {"task_id": task["id"], "iteration_id": task["iteration_id"], "agent": attempt["agent"],
            "attempt_id": attempt["attempt_id"], "phase": task["phase"]}


def collected_entry(task_dir, result_file, phase, revision):
    """Never register a supplied file as a new result. Verify the collector's original digest."""
    if result_file.parent != run_directory(task_dir, revision):
        reject("RESULT_PATH_INVALID", "请使用本任务当前版本的原始验证结果文件。")
    ref = evidence.normalize_task_ref(task_dir, result_file)
    entries = [e for e in evidence.load_registry(task_dir)["evidences"]
               if e.get("status") == "ACTIVE" and e.get("command_result_ref") == ref and e.get("ref") == ref]
    if len(entries) != 1:
        reject("RESULT_NOT_COLLECTED", "没有唯一的采集记录，请由负责人重新执行验证。")
    try:
        return evidence.require_evidence(task_dir, entries[0]["evidence_id"], expected_revision=revision,
                                         expected_phase=phase, allowed_types={"command_ref"})
    except ValueError as exc:
        raise ExecutionEvidenceError("原始结果与登记摘要或当前版本不一致，请重新执行验证。",
                                     code="RESULT_INTEGRITY_INVALID") from exc


def check_result_binding(task_dir, task, attempt, result, entry):
    """Newly consumed results must identify the attempt. Historical queries stay read-only."""
    require_declared(task, result.get("command"))
    meta = result.get("metadata")
    if not isinstance(meta, dict) or not isinstance(meta.get("cwd"), str) or not Path(meta["cwd"]).is_absolute():
        reject("RESULT_BINDING_MISMATCH", "命令结果缺少执行目录，请由负责人重新验证。")
    expected = binding_metadata(task, attempt)
    origin = entry.get("metadata") or {}
    ref = entry.get("command_result_ref")
    if (entry.get("generated_by_agent") != attempt["agent"] or entry.get("phase") != task["phase"]
            or entry.get("ref") != ref or entry.get("revision") != result.get("revision")
            or entry.get("capture_mode") != "DIRECT"
            or origin.get("collector") not in {"generic-execution-evidence-v1", "finish-attempt-auto-evidence-v1"}
            or (Path(task_dir) / ref).resolve().parent != run_directory(task_dir, entry["revision"])
            or ("binding" in origin and origin["binding"] != expected)):
        reject("RESULT_BINDING_MISMATCH", "采集记录与本次任务或负责人不一致，请重新执行验证。")
    # v0.6.1 emitted attempt_id and phase, before the three extra fields existed.
    keys = expected if any(k in meta for k in ("task_id", "iteration_id", "agent")) else ("attempt_id", "phase")
    if any(meta.get(k) != expected[k] for k in keys):
        reject("RESULT_BINDING_MISMATCH", "命令结果与当前任务、负责人或执行尝试不一致，请重新验证。")
    validation_directory(task_dir, attempt["agent"], result["command"], meta["cwd"])
