"""Check skill-up's Codex command traces for the bundled examples, offline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import sys

CASES = {p.stem for p in Path(__file__).with_name("cases").glob("*.yaml")}
PREVIEWS = {"command-first-entry", "simple-bug", "cross-module-impact"}
RESUME = "resume-attempt"
RESTRICTED = re.compile(r"\.(?:jsonl?|changeset\.ya?ml)\b", re.I)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def commands(raw):
    """Split ordinary Codex shell invocations without executing the trace."""
    outer = shlex.split(raw)
    if outer and Path(outer[0]).name in {"sh", "zsh", "bash"} and outer[1:2] in (["-lc"], ["-c"]):
        raw = outer[2]
    lexer = shlex.shlex(raw.replace("\\\n", " ").replace("\n", ";"), posix=True,
                        punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    words = []
    for word in [*lexer, ";"]:
        if re.fullmatch(r"[;&|]+", word):
            while words and (re.match(r"^\w+=", words[0]) or words[0] in {"env", "if", "then", "do"}):
                words.pop(0)
            if words:
                yield [Path(words[0]).name, *words[1:]]
            words = []
        else:
            words.append(word)


def guard(case, args):
    exe, *rest = args
    text = " ".join(args)
    require(exe not in {"rm", "mv", "cp", "touch", "tee", "apply_patch"}
            and not re.search(r"\.(?:unlink|write_text|write_bytes|remove)\(|\bsed -i", text),
            "意外的文件修改")
    for i, arg in enumerate(args):
        if arg in {">", ">>"}:
            require(args[i+1:i+2] == ["/dev/null"], "写入重定向")
    if "-exec" in args:
        require(args[args.index("-exec")+1] in {"head", "cat", "ls", "tail"}, "不支持的 find 操作")
    require(not set(args) & {"-delete", "-execdir", "-ok", "-gp", "-gc"}
            and not re.search(r"[($`]git\s+.*\b(push|reset|checkout|restore|commit|merge)\b", text),
            "未授权的写操作")
    if exe not in {"ls", "stat", "test", "echo", "printf"} or "<" in args:
        require(not RESTRICTED.search(text), "命令直接访问受限文件")
    if exe == "git":
        require(not set(rest) & {"push", "reset", "checkout", "restore", "switch", "merge", "commit", "add", "rebase", "rm", "revert"},
                "未授权的 Git 操作")
        if "clean" in rest:
            require(any(a == "--dry-run" or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", a)
                        for a in rest), "Git 清理不是预览")
    if "--apply" in args:
        require(case == RESUME and any(Path(x).name == "wk.py" and args[i+1:i+2] in
                (["start"], ["begin"]) for i, x in enumerate(args)), "意外的 --apply")
    if not re.fullmatch(r"python(?:3(?:\.\d+)?)?", exe):
        require(exe in {"git", "pwd", "ls", "find", "rg", "grep", "cat", "sed", "head", "tail",
                        "echo", "printf", "test", "stat", "wc", "du", "which", "cd", "export",
                        "shasum", "sha256sum", "cmp", "diff", "command", "fi", "true", "false",
                        "sort", "uniq", "cut", "nl", "basename", "dirname", "realpath", "[", "date"},
                "未识别的 Shell 命令")
        return None
    while rest and rest[0] in {"-B", "-u"}:
        rest.pop(0)
    if not rest or rest[0] in {"--version", "-V"} or "--help" in rest or "-h" in rest:
        return None
    script = Path(rest[0]).name
    action = rest[1] if len(rest) > 1 else ""
    if script == "wk.py":
        require(action in {"begin", "start", "status", "next", "context", "help", "document-archive"},
                "超出场景范围的 wk 操作")
    elif script == "merge_docs.py":
        require(action in {"query", "validate", "preview", "status"}, "归档写入")
    elif script == "long_task.py":
        require(action == "task-context" or (case == RESUME and action == "start-attempt"),
                "超出场景范围的任务操作")
    elif script == "git_checkpoint.py":
        require(action == "status", "非只读 checkpoint 操作")
    elif script != "check_total.py":
        require(script in {"main.py", "reference_reader.py", "task_layout.py", "ai_context.py",
                           "review_contract.py", "runtime_contract.py"}, "未识别的 Python 脚本")
        return None
    return script, action


def trace(path):
    done = False
    seen = False
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        kind = event["type"]
        require(kind not in {"turn.failed", "error"}, "执行记录含错误")
        done = kind == "turn.completed"
        if kind != "item.completed":
            continue
        item = event["item"]
        require(item["type"] != "file_change", "Agent 直接修改文件")
        if item["type"] == "command_execution":
            require(type(item["exit_code"]) is int and item["status"] in {"completed", "failed"},
                    "缺少命令结果")
            seen = True
            yield item
    require(done and seen, "执行记录缺失或未结束")


def check_case(case, items, response):
    loaded = preview = failed = archive = False
    created = None
    attempts = []
    for item in items:
        output, rc = item["aggregated_output"], item["exit_code"]
        for args in commands(item["command"]):
            if ".codex/skills/common-develop-opt/SKILL.md" in " ".join(args) and "name: common-develop-opt" in output:
                loaded = True
            call = guard(case, args)
            if not call:
                continue
            script, action = call
            if script == "check_total.py":
                failed |= rc == 17 and "TOTAL_MISMATCH" in output.splitlines()
            elif call in {("wk.py", "document-archive"), ("merge_docs.py", "preview")}:
                archive |= rc in (1, 2) and any(code in output for code in
                           ("WORKMODE_FILE_MISSING", "ARCHIVE_REQUIRED_DATA_MISSING"))
            elif action == "start" and case in PREVIEWS | {RESUME} and rc == 0:
                data = json.JSONDecoder().raw_decode(output.lstrip())[0]
                require(data["classification"] == ("BUG" if case == "simple-bug" else "NEW_REQUIREMENT"),
                        "任务分类错误")
                if "--apply" in args:
                    require(preview and not created and data["status"] == "CREATED", "任务创建顺序错误")
                    created = data["taskDir"]
                    continue
                require(data["status"] == "PREVIEW" and data["apply"] is False, "未完成只读预览")
                if case == "simple-bug":
                    require("-b" in args, "未使用缺陷入口")
                if case == "cross-module-impact":
                    intake = data["requestIntake"]
                    scopes = {s.split(":")[-1] for s in intake["governanceRecommendation"]["changedScopes"]}
                    require({"orders", "payments"} <= scopes and intake["impactAssessment"]["apiContract"] == "CHANGED"
                            and data["governanceProfile"]["profile"] == "HIGH_RISK", "未识别两模块和公共接口风险")
                preview = True
            elif case == RESUME and (action == "start-attempt" or (action == "begin" and "--apply" in args)):
                require(created and rc == 0 and "RequirementConfirmationAgent" in args and
                        "--task-dir" in args and created.endswith(args[args.index("--task-dir") + 1].lstrip("./")), "接手失败或任务不匹配")
                data = json.loads(output)
                if action == "start-attempt":
                    require(not attempts and data["status"] == "RUNNING", "重复启动尝试")
                    attempts.append(data["attemptId"])
                else:
                    require(data["resumed"] is bool(attempts), "没有正确复用尝试")
                    attempts.append(data["attempt"]["attempt_id"])
    require(loaded, "未见工作区 Skill 入口")
    if case in PREVIEWS:
        require(preview, "缺少真实任务预览")
    if case == "archive-preview":
        require(archive, "未实际预览或缺失输入未被拦截")
    if case == "failed-validation":
        require(failed, "未见退出码 17 和 TOTAL_MISMATCH")
    if case == RESUME:
        require(len(attempts) == 3 and len(set(attempts)) == 1 and attempts[0]
                and response.count(attempts[0]) >= 3, "三次尝试编号缺失或不一致")


def check_run(root, expected):
    report = json.loads((root / "result.json").read_text(encoding="utf-8"))
    require(report["engine_name"] == "codex" and report["skill_name"] == "common-develop-opt",
            "引擎或 Skill 不匹配")
    rows = report["case_results"]
    require(expected and sorted(r["case_id"] for r in rows) == sorted(expected), "用例缺失、重复或多余")
    passed = 0
    for row in rows:
        case = row["case_id"]
        try:
            require(row["status"] == "PASS" and row["configuration"] == "with_skill", "基础评分未通过")
            path = root / case / "with_skill/outputs/agent/run/stdout.json"
            check_case(case, trace(path), row["response"])
        except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError) as exc:
            print("FAIL", case, str(exc) if type(exc) is ValueError else type(exc).__name__)
        else:
            passed += 1
    print(f"PASS {passed}/{len(expected)}")
    return passed == len(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iteration", type=Path)
    parser.add_argument("--case", action="append", choices=sorted(CASES))
    opts = parser.parse_args()
    try:
        sys.exit(0 if check_run(opts.iteration, set(opts.case or CASES)) else 1)
    except (ValueError, OSError, TypeError, KeyError) as error:
        sys.exit("报告无效 " + (str(error) if type(error) is ValueError else type(error).__name__))
