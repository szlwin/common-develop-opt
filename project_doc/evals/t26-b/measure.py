"""从 Codex 的实测记录核对提示词、可用技能和入口读取。只打印脱敏摘要。"""
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from prepare import PAIRED, cases

# 复用仓库内的命令事件配对检查。评测记录只作输入，不执行其中的命令。
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills/common-develop-opt/evals"))
from check_run import SKILL_DIR, commands, trace_events
from records import verdict


def digest(data):
    return sha256(data).hexdigest()


def check_prompt(raw, prompt):
    inputs = []
    available = set()
    for line in raw.splitlines():
        item = json.loads(line)
        if item["type"] != "response_item":
            continue
        message = item["payload"]
        if message.get("type") != "message":
            continue
        for part in message.get("content", []):
            text = part.get("text", "")
            if message.get("role") == "user" and not text.startswith("<environment_context>"):
                inputs.append(text.strip())
            if message.get("role") == "developer":
                available.update(re.findall(r"(?m)^- common-develop-opt: .*?/common-develop-opt/SKILL\.md\)", text))
    if inputs != [prompt.strip()] or not available:
        raise ValueError("实测输入与样例不一致，或无法确认技能在候选列表中")
    return len(available)


def observe(raw, entry):
    events = [json.loads(line) for line in raw.splitlines()]
    if not events or events[-1]["type"] != "turn.completed" or any(
            e["type"] in {"error", "turn.failed"} for e in events):
        raise ValueError("执行中断，不能计为未触发")
    if not any(e.get("item", {}).get("type") in {"command_execution", "file_change"} for e in events):
        return "none", "", "", 0
    items = list(trace_events(raw))
    for n, item in enumerate(items, 1):
        output = item["aggregated_output"]
        if entry.strip() not in output:
            continue
        # 只把工作区相对路径的直接读取自动归类。全局路径、切换目录等需另查。
        source = "review"
        for argv in commands(item["command"]):
            if argv[0] == "cd":
                break
            if argv[0] in {"cat", "head", "sed"} and SKILL_DIR + "/SKILL.md" in argv[1:]:
                source = "workspace"
                break
        return source, n, item["exit_code"], len(items)
    partial = any("name: common-develop-opt" in item["aggregated_output"] for item in items)
    return ("review" if partial else "none"), "", "", len(items)


def measure(package, iteration):
    report = json.loads((iteration / "result.json").read_bytes())
    expected = {c["id"]: c["input"]["prompt"] for c in cases(package)}
    rows = report["case_results"]
    if report["engine_name"] != "codex" or sorted(r["case_id"] for r in rows) != sorted(expected):
        raise ValueError("引擎或样例列表不一致")
    entry = (package / "SKILL.md").read_text(encoding="utf-8")
    for row in rows:
        name = row["case_id"]
        if row["configuration"] != "with_skill" or row["status"] not in {"PASS", "FAIL"}:
            raise ValueError("执行不完整 " + name)
        folder = iteration / name / "with_skill/outputs/agent/run"
        rollout, = folder.glob("rollout-*.jsonl")
        log = rollout.read_bytes()
        trace = (folder / "stdout.json").read_bytes()
        count = check_prompt(log, expected[name])
        observed = observe(trace, entry)
        checked = "NA"
        if name in PAIRED:
            checked = verdict(name, list(trace_events(trace)) if observed[-1] else [], row["response"])
        yield (name, count, *observed, row["status"], checked, digest(trace), digest(log))


if __name__ == "__main__":
    results = list(measure(Path(sys.argv[1]), Path(sys.argv[2])))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case_id", "candidates", "entry", "first_read", "event_exit", "commands", "base", "checked",
                     "trace_sha256", "rollout_sha256"))
    writer.writerows(results)
