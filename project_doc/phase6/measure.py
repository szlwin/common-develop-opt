"""Reproduce the phase 6 CLI measurements with two unpacked, trusted releases.

This is a local experiment, not a Skill command. It only prints aggregate facts
and timing samples. Raw command responses are held in memory only.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import tiktoken

PM = "ProjectManagerAgent"
CASES = [
    ("P01", "java", "连接关闭异常时仍要完成其他连接的清理", "BUG", ["model"]),
    ("P02", "web", "执行记录的时间显示秒，其他列表仍显示时分", "NEW_REQUIREMENT", ["web"]),
    ("P03", "web", "复用展示层时间格式化器，保持各列表精度", "SIMPLE_OPTIMIZATION", ["web"]),
    ("P04", "java", "配置入口兼容旧格式并同步两个模块", "NEW_REQUIREMENT", ["loader", "parser"]),
    ("P05", "java", "新格式输入必须拒绝，已加载的配置保持不变", "REQUIREMENT_CHANGE", ["loader", "parser"]),
]
IMPACTS = ("business-logic", "data-model", "api-contract", "permission", "workflow",
           "persistence", "external-side-effect", "migration", "dependency")
EXTRA = [("status",), ("next", "--explain"), ("context",)]
COLUMNS = ("release", "case", "step", "repeat", "ms", "output_tokens", "status", "phase", "role", "risk")


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def intake(case, title, kind, scopes, ids):
    args = ["-b" if kind == "BUG" else "-f", title]
    if kind != "BUG":
        args += ["--classification", kind.lower().replace("_", "-")]
    for scope in scopes:
        args += ["--changed-scope", "module:" + scope]
    if case == "P03":
        args += ["--related-feature", ids["P02"]]
        for name in IMPACTS:
            args += ["--" + name + "-impact", "NONE"]
    if case == "P04":
        args += ["--api-contract-impact", "CHANGED", "--dependency-impact", "CHANGED"]
    if case == "P05":
        args += ["--related-feature", ids["P04"], "--reason", "补充失败行为"]
    return args


def invoke(wk, cwd, args):
    start = time.perf_counter_ns()
    proc = subprocess.run([sys.executable, "-B", str(wk), *args, "--json"], cwd=cwd,
                          capture_output=True, encoding="utf-8", timeout=90,
                          env=dict(os.environ, PYTHONUTF8="1"))
    elapsed = (time.perf_counter_ns() - start) / 1e6
    data = json.loads(proc.stdout)
    check(proc.returncode == 0, f"{args[0]} exit {proc.returncode}: {data.get('reasonCode')}")
    return data, elapsed, proc.stdout


def action(data):
    check(data["status"] == "READY" and data["actionPlan"] and data["readOnly"],
          "expected a read-only handoff")
    return {k: data[k] for k in ("taskId", "currentPhase", "requiredAgent", "revision",
                                 "actionPlan", "stopConditions", "requiredInputs", "blockers")}


def run(opts, writer):
    codec = tiktoken.get_encoding("o200k_base")
    packages = {"0.4": opts.before, "0.5": opts.after}
    ids = {v: {} for v in packages}
    for index, (case, project, title, kind, scopes) in enumerate(CASES):
        order = list(packages.items())
        for version, package in (order[::-1] if index % 2 else order):
            wk = package.resolve() / "scripts/wk.py"
            cwd = getattr(opts, project).resolve()
            root = opts.output.resolve() / version / project
            start = ["start", "-g", PM, "--doc-root", str(root), "--version", "V_PILOT",
                     *intake(case, title, kind, scopes, ids[version])]
            preview, _, _ = invoke(wk, cwd, start)
            check(preview["status"] == "PREVIEW" and preview["classification"] == kind
                  and not Path(preview["taskDir"]).exists(), "unexpected preview")
            risk = preview["governanceProfile"]["profile"]
            if case == "P04":
                check(risk == "HIGH_RISK", "public API change underrated")
            created, ms, raw = invoke(wk, cwd, start + ["--apply"])
            check(created["status"] == "CREATED" and created["taskDir"] == preview["taskDir"]
                  and created["classification"] == kind, "creation mismatch")
            ids[version][case] = created["targetId"]
            task = ["--task-dir", created["taskDir"]]
            def record(step, n, duration, result, text):
                writer.writerow([version, case, step, n, round(duration, 3),
                                 sum(len(codec.encode_ordinary(part)) for part in text),
                                 result["status"], result.get("currentPhase", ""),
                                 result.get("requiredAgent", ""), risk])

            record("create", 0, ms, created, [raw])
            # Warm both paths before timing and retain the same task state.
            common = ["-g", PM, *task]
            base, _, _ = invoke(wk, cwd, ["begin", *common])
            expected = action(base)
            for n in range(opts.repeats + 1):
                for wide in ([True, False] if n % 2 else [False, True]):
                    outputs, duration = [], 0
                    for cmd in (EXTRA if wide else []) + [("begin",)]:
                        data, ms, raw = invoke(wk, cwd, [*cmd, *common])
                        check(data["currentPhase"] == base["currentPhase"], "phase changed")
                        outputs.append(raw)
                        duration += ms
                    check(action(data) == expected, "handoff changed")
                    if n:
                        record("expanded" if wide else "direct", n, duration, data, outputs)
            if case == "P05":
                owner = base["requiredAgent"]
                check(owner == "RequirementConfirmationAgent", "unexpected owner")
                attempt = projection = None
                for n in range(3):
                    result, ms, raw = invoke(wk, cwd, ["begin", "-g", owner, *task, "--apply"])
                    current = result["attempt"]["attempt_id" if n else "attemptId"]
                    check(current and result["resumed"] is (n > 0) and (not n or current == attempt)
                          and result["taskId"] == base["taskId"], "attempt mismatch")
                    context, _, _ = invoke(wk.with_name("long_task.py"), cwd, [
                        "task-context", "-g", owner, *task, "--task-id", base["taskId"]])
                    event = context["eventProjection"]
                    stamp = (event["source_event_seq"], event["source_digest"])
                    check(context["task"]["attempts"] == 1 and stamp[0] and stamp[1]
                          and context["currentAttempt"]["attempt_id"] == current
                          and (not n or stamp == projection), "duplicate event or wrong attempt")
                    projection = stamp
                    attempt = current
                    record("resume" if n else "first", n, ms, result, [raw])
            print(version, case, kind, risk, "OK", flush=True)
        check(ids["0.4"][case] == ids["0.5"][case], "different targets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["before", "after", "java", "web", "output"]:
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=4)
    opts = parser.parse_args()
    check(opts.repeats > 0 and opts.repeats % 2 == 0, "use an even repeat count")
    check(opts.before.resolve() != opts.after.resolve(), "use distinct package directories")
    for directory in (opts.before, opts.after, opts.java, opts.web):
        check(not opts.output.resolve().is_relative_to(directory.resolve()), "use a separate output directory")
    opts.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (opts.output / "samples.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(COLUMNS)
        run(opts, writer)
