"""Human-facing instructions for the five daily wk commands."""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from .command_paths import SCRIPTS, render_command
from .command_plan import executable_command


def task_choices(tasks, phase):
    return [{"taskId": task["id"], "owner": task["owner_agent"], "status": task["status"]}
            for task in tasks if task.get("phase") == phase and task.get("id") and task.get("owner_agent")
            and task.get("status") in {"RUNNING", "PENDING", "READY", "REWORK", "FAILED"}]


def missing_selector(choices, *, action="begin"):
    message = ("请从本次返回的任务中核对编号和负责人，用 --task-id 指定。仅在任务已变化时再查 wk status。"
               "如有疑问，请 ProjectManagerAgent 核对任务计划。" if choices else
               "当前阶段没有可用的任务编号。请 ProjectManagerAgent 核对并补齐本阶段的任务计划，"
               "再用 wk status 查看任务编号和负责人。若旧单缺少计划，尚未执行时可核实后用 long_task.py init --reuse 补回入口任务。已有执行记录时请恢复原计划。")
    return dict(action=action, status="BLOCKED", reasonCode="TASK_ID_REQUIRED", message=message,
                requiredAgent="ProjectManagerAgent", requiredInputs=["TASK_ID"], taskChoices=choices,
                actionPlan=[], repairPlan=[], recommendedCommand="", nextCommand={})


def _wk(action, directory, agent, *flags):
    return render_command([sys.executable, str(SCRIPTS / "wk.py"), action, "-g", agent,
                           "--task-dir", str(Path(directory).resolve()), *flags])


_LABELS = {
    "requirement_confirmation": "需求确认", "requirement_analysis": "需求分析",
    "development": "开发", "testing": "测试", "code_review": "代码审查",
    "completion_verification": "完成验证", "design": "设计", "design_review": "设计审查",
    "READY": "可以接手", "PENDING": "待接手", "RUNNING": "进行中", "REWORK": "待返工",
    "FAILED": "失败", "PASSED": "通过", "BLOCKED": "暂时无法推进", "PARTIAL": "尚未完成",
    "DONE": "已完成", "COMPLETED": "已完成", "INVALID": "状态异常",
}


def _label(value):
    return _LABELS.get(value, value)


def _start(result):
    guide = result["decisionGuide"]
    status = result["status"]
    if status == "BLOCKED":
        return result["reason"] + " 可选新需求 new-requirement、需求变更 requirement-change 或简单优化 simple-optimization。"
    lines = [("已创建 " if status == "CREATED" else "预览 ") + result["targetId"],
             "影响范围  " + guide["currentFacts"], "建议  " + guide["recommendedChoice"],
             "理由  " + guide["why"], guide["actualRisk"]]
    if status == "PREVIEW":
        lines.append("确认分类和范围后，在原命令末尾加 --apply 创建任务。")
    else:
        lines.append("下一步  查看任务负责人和接手方式")
        lines.append(_wk("begin", result["taskDir"], result["nextCommand"]["requiredAgent"]))
    return "\n".join(lines)


def daily_summary(result: dict[str, Any], args) -> str:
    action = args.command
    if action == "start":
        return _start(result)
    owner = result.get("requiredAgent") or result.get("nextAgent") or result.get("owner")
    phase = result.get("currentPhase") or result.get("phase")
    lines = [" · ".join(v for v in (result.get("targetId"), _label(phase), _label(result.get("status")), owner) if v)]
    choices = result.get("taskChoices") or []
    if action == "status" or "TASK_ID" in result.get("requiredInputs", []):
        lines.extend(f"任务编号  {c['taskId']}  {c['owner']}  {_label(c['status'])}" for c in choices)
    if action == "finish":
        if result.get("validationExecuted") is False:
            lines.append("本次只预览，尚未执行验证。")
        for check in result.get("validationResults", []):
            label = {"FINISH_OWNER_REQUIRED": "请由该任务的负责人执行验证。",
                     "FINISH_REVISION_REQUIRED": "请由负责人核实候选产物版本，用 --revision 指定。",
                     "CURRENT_REVISION_EVIDENCE_STALE": "请核对当前版本并重新取证。"}.get(check.get("reasonCode"))
            lines.append(label or check.get("message") or f"验证  {_label(check['status'])}  {check.get('evidenceId') or check.get('errorCode') or ''}".strip())
    reason = result.get("reasonCode")
    if result.get("errors"):
        lines.append(str(result["errors"][0]))
    elif reason in {"FINISH_OWNER_REQUIRED", "FINISH_REVISION_REQUIRED", "CURRENT_REVISION_EVIDENCE_STALE"}:
        return "\n".join(lines)
    elif result.get("requiredInputs") or reason in {"BEGIN_TASK_MISSING", "PROGRESS_ACTION_INCOMPLETE"}:
        lines.append(result.get("message") or "请先补充必要信息。")
        if result.get("requiredInputs") and "TASK_ID" not in result["requiredInputs"]:
            lines.append("需要补充  " + "、".join(result["requiredInputs"]))
    elif action == "finish" and result.get("validationExecuted") is False and reason == "ACTIVE_ATTEMPT":
        if args.agent != owner:
            lines.append(f"请由任务负责人 {owner} 核对候选产物的版本并执行验证。")
        elif not args.revision and not result.get("revision"):
            lines.append("请核对候选产物的实际版本，用 --revision 指定版本，再加 --apply 执行验证。")
        else:
            lines.append("核对版本和验证目录后，在原命令末尾加 --apply 执行验证。")
    elif result.get("status") in {"DONE", "COMPLETED"}:
        lines.append("任务已完成。")
    elif action == "status" and result.get("diagnosticsRun") is False:
        lines.append("查看详情  " + _wk("status", args.task_dir, args.agent))
    elif result.get("progressCommand") and result.get("applySteps"):
        lines.extend(["请 ProjectManagerAgent 核对本次操作和计划摘要，再推进一步。", result["progressCommand"]])
    elif (reason == "ACTIVE_ATTEMPT" or result.get("attempt")) and owner:
        if "resumed" in result:
            lines.append(("已恢复 " if result["resumed"] else "已启动 ") + result["taskId"] + "  尝试编号  " + result["attempt"]["attemptId"])
        if action == "finish" and "validationResults" in result:
            lines.append("当前尝试仍在进行。请负责人核对验证结果并完成本次任务，再由 ProjectManagerAgent 用 wk progress 查看进度。")
        else:
            lines.append(f"请 {owner} 继续当前任务。完成改动后用 wk finish 预览验证，确认版本后再加 --apply。")
            flags = ["--task-id", result["taskId"]] if result.get("taskId") else []
            lines.append(_wk("finish", args.task_dir, owner, *flags))
    elif (result.get("classification") == "EXECUTION_REQUIRED" and owner and result.get("taskId")
          and result.get("status") != "BLOCKED"):
        lines.append(f"由 {owner} 接手任务，核对编号后执行")
        lines.append(_wk("begin", args.task_dir, owner, "--task-id", result["taskId"], "--apply"))
    else:
        lines.append(result.get("message") or result.get("nextAction") or "请核对当前阶段条件。")
        command = (result.get("nextCommand") or {}).get("command")
        if executable_command(command) and result.get("status") != "BLOCKED":
            lines.append(command)
    return "\n".join(lines)
