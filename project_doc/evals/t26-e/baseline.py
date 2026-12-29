"""从包外留存记录复算 v0.6.3 指标。默认核对快照，不执行记录里的命令。"""
import argparse
from collections import Counter
import csv
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
EVALS = ROOT.parent
sys.path.insert(0, str(EVALS / "t26-d"))
sys.path.insert(0, str(EVALS.parents[1] / "skills/common-develop-opt/evals"))
import records
from check_run import require
import summary

REVISION = "fa44f6aadb8737db3258431febe04e6b05b46286"
ORIGINAL = "45a9834cb27032455264efcf8469b8773d72d15141a0fd33014d799651eb176d"
RESCORE = "5a6537cccc9987ce1469825a0d65f406f58c9b1f76456d0bf22c0de4bc513ba4"
HEADER = ("version", "cohort", "metric", "numerator", "denominator", "unit")


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def observations(run, path, usage):
    rows = read(EVALS / path)
    expected = sorted(name for key, name in usage if key == run)
    require(sorted(r["case_id"] for r in rows) == expected, run + " 样例不完整")
    for row in rows:
        ref = usage[run, row["case_id"]]
        require(row["base"] == ref["status"] and int(row["candidates"]) > 0
                and all(row[k] == ref[k] for k in ("trace_sha256", "rollout_sha256")), run + " 记录不匹配")
        if row["base"] == "ERROR":
            require(row["entry"] == "incomplete", "中断不能计入未触发")
        else:
            require(int(row["commands"]) == ref["commands"], run + " 命令数不符")
    return rows


def metrics():
    usage = summary.check(summary.read("usage.csv"))
    by_case = {(r["run"], r["case_id"]): r for r in usage}
    manifest = summary.read("runs.csv")
    require([r["run"] for r in manifest] == list(summary.EXPECTED), "轮次不一致")
    reports = {r["run"]: r["report_sha256"] for r in manifest}
    original, current = Counter(), Counter()
    for run in summary.FULL:
        data = records.load(EVALS / "t26-a" / f"0.6.3-fa44f6a-r{run[1]}.json")
        require(data["revision"] == REVISION and data["checker_sha256"] == ORIGINAL
                and data["report_sha256"] == reports[run], run + " 版本或报告不符")
        for row in data["cases"]:
            name = row["case_id"]
            ref = by_case[run, name]
            require(row["base"] == ref["status"] and row["trace_sha256"] == ref["trace_sha256"]
                    and len(row["commands"]) == ref["commands"], name + " 轨迹不符")
            original[name] += row["base"] == row["checked"] == "PASS"
            current[name] += row["base"] == records.score(row) == "PASS"
    full = [r for r in usage if r["run"] in summary.FULL]
    for key, counts in (("original", original), ("rescore", current)):
        yield "A124", key + "_passed", sum(counts.values()), len(full), "fraction"
        yield "A124", key + "_all_rounds", sum(n == len(summary.FULL) for n in counts.values()), len(counts), "fraction"

    b = observations("B", "t26-b/observed.csv", by_case)
    yield "B", "entry_read", sum(r["entry"] == "workspace" for r in b), len(b), "fraction"
    yield "B", "first_event", sum(r["entry"] == "workspace" and r["first_read"] == "1" for r in b), len(b), "fraction"
    paired = [r for r in b if not r["case_id"].startswith("plain-")]
    plain = [r for r in b if r["case_id"].startswith("plain-")]
    require((len(paired), len(plain)) == (8, 4), "B 组样例分类不符")
    yield "B-paired", "entry_and_checks", sum(r["entry"] == "workspace" and r["checked"] == "PASS"
                                              for r in paired), len(paired), "fraction"
    yield "B-plain", "entry_read", sum(r["entry"] == "workspace" for r in plain), len(plain), "fraction"
    c = observations("C", "t26-c/observed.csv", by_case)
    retry = observations("C-retry", "t26-c/control-retry.csv", by_case)
    require({r["case_id"] for r in c if r["group"] == "control"} == {"simple-bug", "command-first-entry"}
            and retry[0]["group"] == "control", "正对照分组不符")
    negatives = [r for r in c if r["group"] == "negative"]
    require(len(negatives) == 12 and all(r["entry"] in {"workspace", "none"} and r["base"] == "PASS"
                                        for r in negatives), "存在未核实的负例")
    yield "C-negative", "entry_read", sum(r["entry"] == "workspace" for r in negatives), len(negatives), "fraction"
    yield "C-negative", "script_used", sum(int(r["script_events"]) > 0 for r in negatives), len(negatives), "fraction"
    for label, group in (("C-control", c), ("C-retry", retry)):
        controls = [r for r in group if r["group"] == "control"]
        passed = sum(r["entry"] == "workspace" and r["control_check"] == "PASS" for r in controls)
        yield label, "completed_and_passed", passed, len(controls), "fraction"

    for key, unit in (("total", "tokens"), ("excluding_cache", "tokens"), ("duration_ms", "ms"), ("commands", "events")):
        yield "A124", "mean_" + key, sum(r[key] for r in full), len(full), unit
        yield "all", "sum_" + key, sum(r[key] for r in usage), 1, unit
    yield "all", "interrupted", sum(r["status"] == "ERROR" for r in usage), len(usage), "fraction"
    yield "all", "cache_hit", sum(r["cached_input_tokens"] for r in usage), sum(r["input_tokens"] for r in usage), "fraction"
    yield "all", "wall_sum", sum(int(r["wall_ms"]) for r in manifest), 1, "ms"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", action="store_true", help="输出当前复算值，供另存对照")
    args = parser.parse_args()
    rows = [("0.6.3", *m) for m in metrics()]
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows(rows)
    else:
        checker = records.sha(Path(records.checker.__file__).read_bytes())
        if checker != RESCORE:
            print("当前评分器与 T26-E 不同，复判项仅供对照。当前 SHA-256", checker)
        saved = read(ROOT / "baseline.csv")
        expected = [dict(zip(HEADER, map(str, row))) for row in rows]
        if saved != expected:
            for row in expected:
                if row not in saved:
                    print("指标有变化", row)
            sys.exit("复算结果与快照不一致，请核对记录和评分器版本")
        print(f"已核对 {len(rows)} 项指标，未改写原始记录。")
