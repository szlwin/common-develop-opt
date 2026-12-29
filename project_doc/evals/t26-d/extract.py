"""从 T26-A 至 C 的本机原件提取用量，不写入提示词、路径、响应或命令正文。"""
import argparse
import csv
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[2] / "skills/common-develop-opt/evals"))
from records import TRACE, checker, load, sha, timestamp
from check_run import require

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
RUNS = ("A1", "A2", "A3", "A4", "B", "C", "C-retry")


def originals(run):
    """与之前核对过的脱敏记录比对。A3 只有报告摘要，无法导出完整轮次。"""
    if run == "A3":
        return {}
    if run.startswith("A"):
        data = load(ROOT.parent / "t26-a" / f"0.6.3-fa44f6a-r{run[1]}.json")
        return {r["case_id"]: (r["trace_sha256"], None, len(r["commands"])) for r in data["cases"]}
    name = "control-retry.csv" if run == "C-retry" else "observed.csv"
    with (ROOT.parent / ("t26-" + run[0].lower()) / name).open(encoding="utf-8") as f:
        return {r["case_id"]: (r["trace_sha256"], r["rollout_sha256"], int(r["commands"]) if r["commands"] else None)
                for r in csv.DictReader(f)}


def usage(row, events, log):
    # token_count 是累计快照。中断后可能再次出现最后一次快照。
    snapshots = [e["payload"]["info"]["total_token_usage"] for e in log
                 if e["type"] == "event_msg" and e["payload"].get("type") == "token_count"
                 and e["payload"].get("info")]
    require(snapshots and events, "缺少用量或执行事件")
    final = snapshots[-1]
    values = [final[k] for k in FIELDS]
    entered, cached, generated = values
    require(all(type(v) is int and v >= 0 for v in values) and cached <= entered
            and entered + generated == final["total_tokens"], "缓存或总量无效")
    require((entered, generated) == (row["input_tokens"], row["output_tokens"]), "报告与累计用量不符")
    if row["status"] == "PASS":
        require(events[-1]["type"] == "turn.completed"
                and all(events[-1]["usage"][k] == final[k] for k in FIELDS), "结束事件与累计用量不符")
    else:
        require(row["status"] == "ERROR" and events[-1]["type"] == "turn.failed"
                and "usage limit" in events[-1]["error"]["message"], "未知中断类型")
    return values


def command_count(raw, events, status):
    if status == "PASS":
        require(not any(e["type"] in {"turn.failed", "error"} for e in events), "完整轮次中出现执行错误")
        if any(e.get("item", {}).get("type") == "command_execution" for e in events):
            return len(list(checker.trace_events(raw)))
        return 0
    # 中断的执行没有 turn.completed，不能当作完整评测交给评分器。
    pending, completed = {}, set()
    for event in events:
        item = event.get("item", {})
        if item.get("type") != "command_execution":
            continue
        key = item["id"]
        if event["type"] == "item.started":
            require(key not in pending and key not in completed, "重复命令")
            pending[key] = item["command"]
        elif event["type"] == "item.completed":
            require(pending.pop(key, None) == item["command"] and type(item["exit_code"]) is int,
                    "命令未配对")
            completed.add(key)
    require(not pending, "有未结束的命令，需另行核实")
    return len(completed)


def start_help(events):
    """仅对单独执行的 wk start 帮助查询计量，输出字符数不等于 Token。"""
    matches = []
    for e in events:
        item = e.get("item", {})
        if e["type"] != "item.completed" or item.get("type") != "command_execution":
            continue
        if "help --script wk --command start" in item["command"]:
            parts = list(checker.commands(item["command"]))
            if len(parts) == 1 and item["exit_code"] == 0:
                matches.append(("json" if "--json" in parts[0] else "text", len(item["aggregated_output"])))
    require(len(matches) <= 1, "同一任务多次查询 start 帮助，须拆开统计")
    return matches[0] if matches else ("", 0)


def collect(run, directory, manifest):
    expected_hash = manifest["report_sha256"]
    raw = (directory / "result.json").read_bytes()
    require(sha(raw) == expected_hash, run + " 原报告摘要不符")
    report = json.loads(raw)
    previous = originals(run)
    rows = report["case_results"]
    require(report["engine_name"] == "codex" and sorted(r["case_id"] for r in rows)
            == sorted(previous or checker.CASES), "引擎或样例集合不符")
    wall = timestamp(report["end_time"]) - timestamp(report["start_time"])
    require(wall.total_seconds() > 0 and round(wall.total_seconds()*1000) == int(manifest["wall_ms"])
            and (report["start_time"], report["end_time"]) == (manifest["started"], manifest["ended"]),
            "起止时间不符")
    for row in rows:
        name = row["case_id"]
        require(row["configuration"] == "with_skill" and row["observed_version"] == manifest["codex"], "样例配置或版本不符")
        path = directory / name / TRACE
        trace = path.read_bytes()
        rollout, = path.parent.glob("rollout-*.jsonl")
        log = rollout.read_bytes()
        events = list(map(json.loads, trace.splitlines()))
        tokens = usage(row, events, map(json.loads, log.splitlines()))
        count = command_count(trace, events, row["status"])
        if previous:
            th, lh, n = previous[name]
            require(sha(trace) == th and (lh is None or sha(log) == lh)
                    and (n is None or count == n), run + "/" + name + " 事件与留存记录不符")
        yield (run, name, row["status"], row["duration_ms"], *tokens, count, *start_help(events), sha(trace), sha(log))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs=len(RUNS), help="依次提供 A1 A2 A3 A4 B C C-retry 的 iteration 目录")
    args = parser.parse_args()
    with (ROOT / "runs.csv").open(encoding="utf-8") as f:
        manifest = list(csv.DictReader(f))
    require(tuple(m["run"] for m in manifest) == RUNS, "运行清单不符")
    result = [row for m, path in zip(manifest, args.directories)
              for row in collect(m["run"], path, m)]
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("run", "case_id", "status", "duration_ms", *FIELDS, "commands",
                     "start_help", "help_chars", "trace_sha256", "rollout_sha256"))
    writer.writerows(result)
