"""复核 T26-C 已完成的 Codex 事件。仅保留计数、分类和原件摘要。"""
import argparse
import csv
import json
from pathlib import Path
import re
import sys

from probe import CONTROLS, EDITS, cases
from measure import check_prompt, digest, observe, trace_events, verdict


def inspect(raw, entry, name):
    # T26-B 不接受文件修改。这里单独核对修改事件，再把完整的命令事件交给同一套检查。
    events = [json.loads(line) for line in raw.splitlines() if line.strip()]
    lines, edits, tools = [], [], set()
    for event in events:
        item = event.get("item", {})
        if item.get("type") == "file_change":
            if name not in EDITS:
                raise ValueError("未授权的文件修改 " + name)
            if event["type"] == "item.completed":
                if item.get("status") != "completed" or not item["changes"]:
                    raise ValueError("文件修改结果待核对 " + name)
                edits.extend(change["path"] for change in item["changes"])
            continue
        if event["type"] == "item.completed" and item.get("type") == "tool_call":
            tools.add(item["tool"])
        lines.append(json.dumps(event, ensure_ascii=False))
    projected = "\n".join(lines).encode()
    source, first, _, count = observe(projected, entry)
    items = list(trace_events(projected)) if count else []
    expected = EDITS[name][1] if name in EDITS else None
    if any(path != expected for path in edits):
        raise ValueError("修改范围待核对 " + name)
    if (tools - {"exec", "apply_patch"} or ("exec" in tools and not items)
            or ("apply_patch" in tools and not edits)):
        raise ValueError("有未核实的工具调用 " + name)
    # 只统计可能的脚本调用，保留人工复核。搜索、脚本帮助和预览不等于实际建单。
    script = re.compile(r"""common-develop-opt/scripts/|\b(?:wk|long_task|merge_docs)\.py\b|(?:^|[\s'"])wk\s""")
    scripts = sum(bool(script.search(it["command"])) for it in items)
    if source == "none" and any("SKILL.md" in it["command"] or "common-develop-opt" in it["command"]
                                for it in items):
        source = "review"
    return source, first, items, scripts, len(edits)


def rows(package, iteration, control_only=None):
    report = json.loads((iteration / "result.json").read_bytes())
    prompts = {c["id"]: c["input"]["prompt"] for c in cases(package)}
    if control_only:
        if control_only not in CONTROLS:
            raise ValueError("仅支持单独复核正对照")
        prompts = {control_only: prompts[control_only]}
    results = report["case_results"]
    if report["engine_name"] != "codex" or sorted(r["case_id"] for r in results) != sorted(prompts):
        raise ValueError("引擎不符或有重复、缺失的样例")
    entry = (package / "SKILL.md").read_text(encoding="utf-8")
    for row in results:
        name = row["case_id"]
        if row["configuration"] != "with_skill" or row["status"] not in {"PASS", "FAIL", "ERROR"}:
            raise ValueError("运行配置或状态未知 " + name)
        run = iteration / name / "with_skill/outputs/agent/run"
        rollout, = run.glob("rollout-*.jsonl")
        log = rollout.read_bytes()
        candidates = check_prompt(log, prompts[name])
        raw = (run / "stdout.json").read_bytes()
        control = name in CONTROLS
        group = "control" if control else "negative"
        if row["status"] == "ERROR":
            yield (name, group, candidates, "incomplete", "", "", "", "", "ERROR", "NA", digest(raw), digest(log))
            continue
        source, first, items, scripts, changes = inspect(raw, entry, name)
        check = verdict(name, items, row["response"]) if control else "NA"
        yield (name, group, candidates, source, first, len(items),
               scripts, changes, row["status"], check, digest(raw), digest(log))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("iteration", type=Path)
    parser.add_argument("--control-only", choices=CONTROLS)
    args = parser.parse_args()
    results = list(rows(args.package, args.iteration, args.control_only))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case_id", "group", "candidates", "entry", "first_read", "commands",
                     "script_events", "patch_paths", "base", "control_check", "trace_sha256", "rollout_sha256"))
    writer.writerows(results)
    for _, group, _, source, _, _, scripts, _, base, check, *_ in results:
        if base != "PASS" or (group == "control" and (source != "workspace" or check != "PASS")):
            sys.exit(1)
        if group == "negative" and (source != "none" or scripts):
            sys.exit(1)
