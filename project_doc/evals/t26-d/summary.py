"""用留存的 CSV 离线复算 T26-D，不依赖原始会话、模型或网络。"""
from collections import Counter
import csv
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent
FULL = ("A1", "A2", "A4")
EXPECTED = {"A1": 12, "A2": 12, "A3": 12, "A4": 12, "B": 12, "C": 14, "C-retry": 1}
INTERRUPTED = {("A3", "resume-attempt"), ("A3", "archive-preview"), ("C", "simple-bug")}
NUMBERS = ("duration_ms", "input_tokens", "cached_input_tokens", "output_tokens", "commands")


def read(name):
    with (ROOT / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def check(rows):
    if Counter(row["run"] for row in rows) != EXPECTED:
        raise ValueError("轮次或样例数量不符")
    seen = set()
    for row in rows:
        key = row["run"], row["case_id"]
        status = "ERROR" if key in INTERRUPTED else "PASS"
        if key in seen or row["status"] != status:
            raise ValueError(f"重复样例或执行状态不符 {key}")
        seen.add(key)
        for k in NUMBERS:
            row[k] = int(row[k])
        ms, entered, cached, generated, commands = (row[k] for k in NUMBERS)
        if ms <= 0 or min(entered, cached, generated, commands) < 0 or cached > entered:
            raise ValueError(f"用量无效 {key}")
        row["total"] = entered + generated
        row["excluding_cache"] = entered + generated - cached
    if not INTERRUPTED <= seen or len({r["trace_sha256"] for r in rows}) != len(rows):
        raise ValueError("中断记录缺失或执行轨迹重复")
    by_run = {run: {name for k, name in seen if k == run} for run in EXPECTED}
    if any(by_run[k] != by_run["A1"] for k in ("A2", "A3", "A4")) or by_run["C-retry"] != {"simple-bug"}:
        raise ValueError("轮次间样例不一致")
    return rows


def report(rows):
    runs = read("runs.csv")
    if [r["run"] for r in runs] != list(EXPECTED):
        raise ValueError("运行清单不符")
    print("组别 次数 输入 缓存命中 输出 合计 扣除命中 逐例累计秒 命令")
    def totals(label, group):
        sums = [sum(r[k] for r in group) for k in (*NUMBERS[1:4], "total", "excluding_cache")]
        print(label, len(group), *sums, round(sum(r["duration_ms"] for r in group)/1000, 3),
              sum(r["commands"] for r in group))

    for run in EXPECTED:
        totals(run, [r for r in rows if r["run"] == run])
    totals("全部", rows)
    good = [r for r in rows if r["status"] == "PASS"]
    totals("完成", good)
    totals("中断", [r for r in rows if r["status"] == "ERROR"])
    full = [r for r in rows if r["run"] in FULL]
    totals("A完整三轮", full)
    totals("C负例", [r for r in rows if r["run"] == "C" and r["case_id"].startswith(("qa-", "explain-", "edit-"))])
    for title, group in [("全部", runs), ("A完整三轮", [r for r in runs if r["run"] in FULL])]:
        print(title, "各轮起止时差合计秒", sum(int(r["wall_ms"]) for r in group)/1000)
    print("组别 平均总量 平均扣除命中 平均秒 平均命令")
    for name, group in [("完成", good), ("A完整三轮", full)] + [
            (name, [r for r in full if r["case_id"] == name]) for name in sorted({r["case_id"] for r in full})]:
        print(name, round(mean(r["total"] for r in group), 1), round(mean(r["excluding_cache"] for r in group), 1),
              round(mean(r["duration_ms"] for r in group)/1000, 2), round(mean(r["commands"] for r in group), 2))
    frequent = [r for r in full if r["case_id"] in {"resume-attempt", "cross-module-impact", "simple-bug"}]
    totals("A三项高用量样例", frequent)
    print("A完整三轮 start 帮助（格式、字符数、次数）",
          Counter((r["start_help"], int(r["help_chars"])) for r in full if r["start_help"]))
    paired = {r["case_id"] for r in rows if r["run"] == "B" and not r["case_id"].startswith("plain-")}
    for label, group in [("A共同样例", full), ("B共同样例", [r for r in rows if r["run"] == "B"])]:
        subset = [r for r in group if r["case_id"] in paired]
        print(label, len(subset), "次，平均总量、扣除命中、毫秒、命令",
              [round(mean(r[k] for r in subset), 3) for k in ("total", "excluding_cache", "duration_ms", "commands")])
    print("A完整三轮中位数", median(r["total"] for r in full), median(r["excluding_cache"] for r in full),
          median(r["duration_ms"] for r in full)/1000, median(r["commands"] for r in full))


if __name__ == "__main__":
    report(check(read("usage.csv")))
