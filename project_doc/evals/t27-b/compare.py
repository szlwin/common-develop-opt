"""离线核对两版各三轮记录。可从包外原件重建逐例表，不执行样例命令。"""
import argparse
import csv
from contextlib import redirect_stdout
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
P1 = ROOT.parent / "p1-0.6.4"
sys.path.insert(0, str(P1))
from measure import FIELDS, measure
from records import checker, load, replay, score, sha, timestamp
from check_run import require

SOURCES = {
    "control": ("0.6.3", "fa44f6aadb8737db3258431febe04e6b05b46286"),
    "candidate": ("0.6.4", "7b69795ee469f2a64000e0b948a139589180a9f1"),
}
CHECKER = "6ffaddaa4700b2692fba9ee7072426e6cdc73f8f16910ed55cd13ed3f5597193"
TABLE_SHA256 = "ba114dfe848ad025c591136d91a08005da2f63522f27a926481264ffdea8bf09"
HEADER = ("run", "case_id", "base", "checked", "entry", "duration_ms", *FIELDS,
          "commands", "start_text", "start_json", "wrong_path", "git_remote",
          "nonzero_events", "codex", "model", "trace_sha256", "report_sha256")


def runs():
    for source, expected in SOURCES.items():
        for number in range(1, 4):
            name = f"{source}-{number}"
            path = P1 / "old-1.json" if name == "control-1" else ROOT / (name + ".json")
            data = load(path)
            require((data["version"], data["revision"]) == expected, name + " 来源不符")
            require(data["checker_sha256"] == CHECKER, name + " 评分器不符")
            yield name, source, data


def rebuild(work):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(HEADER)
    for name, source, record in runs():
        package = work / source / "common-develop-opt"
        results = work / name / "iteration-1"
        with redirect_stdout(sys.stderr):
            replay(record, results)  # 核验提取结果，保留原始失败
        cases = {case["case_id"]: case for case in record["cases"]}
        for values in measure(name, package, results, None):
            row = dict(zip(HEADER, values))
            case = cases[row["case_id"]]
            require(row["checked"] == score(case), name + " 原件与脱敏记录的当前判定不符")
            # cases.csv records the original verdict even when today's checker differs.
            row["checked"] = case["checked"]
            writer.writerow(row[key] for key in HEADER)


def verify():
    table_path = ROOT / "cases.csv"
    require(sha(table_path.read_bytes().replace(b"\r\n", b"\n")) == TABLE_SHA256, "逐例表摘要不符")
    with table_path.open(encoding="utf-8", newline="") as handle:
        table = csv.DictReader(handle)
        require(tuple(table.fieldnames) == HEADER, "逐例表字段不符")
        rows = list(table)
    require(len(rows) == 6 * len(checker.CASES), "样例数量不符")
    traces = set()
    print("当前评分器 SHA-256", sha(Path(checker.__file__).read_bytes()))
    print("轮次  答复和文件通过  原综合通过  复核通过  Shell事件数  整轮秒数  输入加输出  扣除缓存命中后")
    for name, _, data in runs():
        subset = [r for r in rows if r["run"] == name]
        require(sorted(r["case_id"] for r in subset) == sorted(checker.CASES), name + " 样例不符")
        cases = {r["case_id"]: r for r in data["cases"]}
        base = original = current = 0
        for row in subset:
            case = cases[row["case_id"]]
            label = name + "/" + row["case_id"]
            require(row["trace_sha256"] not in traces, label + " 重复执行记录")
            traces.add(row["trace_sha256"])
            require(all(row[key] == case[key] for key in ("base", "checked", "trace_sha256"))
                    and row["report_sha256"] == data["report_sha256"]
                    and row["codex"] == data["codex"]
                    and int(row["commands"]) == len(case["commands"]), label + " 留存信息不符")
            entered, cached, out = (int(row[k]) for k in FIELDS)
            require(0 <= cached <= entered and out >= 0 and int(row["duration_ms"]) > 0, label + " 用量不符")
            now = score(case)
            base += case["base"] == "PASS"
            original += case["base"] == case["checked"] == "PASS"
            current += case["base"] == now == "PASS"
            if case["base"] != "PASS" or case["checked"] != "PASS" or now != "PASS":
                print(label, "base", case["base"], "export", case["checked"], "now", now)
        elapsed = timestamp(data["ended"]) - timestamp(data["started"])
        total = sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in subset)
        print(name, base, original, current, sum(int(r["commands"]) for r in subset),
              round(elapsed.total_seconds(), 1), total, total - sum(int(r["cached_input_tokens"]) for r in subset))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--originals", type=Path, help="从指定目录中的原件重建 CSV 到标准输出")
    args = parser.parse_args()
    if args.originals:
        rebuild(args.originals)
    else:
        verify()
