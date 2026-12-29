"""复算 T27-B 的 36 对同题记录，不执行历史命令。默认核对本目录留存的逐对表。"""
import argparse
from contextlib import redirect_stdout
import csv
from pathlib import Path
from statistics import median
import sys

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / "t27-b"
sys.path.insert(0, str(SOURCE))
import compare
from check_run import require
from records import checker, score, sha

SCORER = "0c35c46bc027bd0a526d9fe8a240d40bdeb45e1c9fdb45c64d1fa2b13ccbe6bd"
RECHECK_SCORER = "646c429afce619a12cd32ca892cca4f4de1f07fa42ab42347db7f85fa6b3ff90"
FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "total", "excluding_cache",
          "duration_ms", "commands", "start_text", "start_json", "wrong_path", "git_remote")
HEADER = ("case_id", "round", "control_pass", "candidate_pass", *("delta_" + k for k in FIELDS))


def metrics(row):
    values = {k: int(row[k]) for k in FIELDS if k not in {"total", "excluding_cache"}}
    values["total"] = values["input_tokens"] + values["output_tokens"]
    values["excluding_cache"] = values["total"] - values["cached_input_tokens"]
    return values


def pair(rows, outcomes):
    index = {}
    for row in rows:
        key = row["run"], row["case_id"]
        require(key in outcomes and key not in index, f"重复或未知记录 {key}")
        index[key] = row
    require(index.keys() == outcomes.keys(), "缺少轮次或样例")
    for name in sorted(checker.CASES):
        for number in (1, 2, 3):
            left, right = (f"control-{number}", name), (f"candidate-{number}", name)
            older, newer = index[left], index[right]
            require(all(older[k] == newer[k] for k in ("codex", "model")), "对照环境不一致")
            a, b = metrics(older), metrics(newer)
            yield (name, number, int(outcomes[left]), int(outcomes[right]), *(b[k]-a[k] for k in FIELDS))


def report(rows, pairs):
    print("v0.6.3 与候选版通过数", sum(p[2] for p in pairs), sum(p[3] for p in pairs))
    print("指标 旧版合计 新版合计 旧版中位数 新版中位数 配对差中位数 降低 持平 增加")
    for i, key in enumerate(FIELDS, 4):
        a, b = ([metrics(r)[key] for r in rows if r["run"].startswith(source + "-")]
                for source in ("control", "candidate"))
        diffs = [p[i] for p in pairs]
        print(key, sum(a), sum(b), median(a), median(b), median(diffs),
              sum(d < 0 for d in diffs), diffs.count(0), sum(d > 0 for d in diffs))
    print("以下均为候选版减旧版，按样例合计三轮或按轮次合计 12 例")
    print("组别 总量 扣除缓存命中 毫秒 Shell事件")
    columns = [HEADER.index("delta_" + k) for k in ("total", "excluding_cache", "duration_ms", "commands")]
    for index in (0, 1):
        for group in sorted({p[index] for p in pairs}):
            print(group, *(sum(p[i] for p in pairs if p[index] == group) for i in columns))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", action="store_true", help="将逐对数据输出到标准输出")
    args = parser.parse_args()
    require(sha(Path(checker.__file__).read_bytes().replace(b"\r\n", b"\n")) in {SCORER, RECHECK_SCORER}, "评分器版本已变化")
    with redirect_stdout(sys.stderr):
        compare.verify()
    outcomes = {(run, case["case_id"]): case["base"] == score(case) == "PASS"
                for run, _, record in compare.runs() for case in record["cases"]}
    with (SOURCE / "cases.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    pairs = list(pair(rows, outcomes))
    if args.csv:
        csv.writer(sys.stdout, lineterminator="\n").writerows([HEADER, *pairs])
    else:
        with (ROOT / "paired.csv").open(encoding="utf-8", newline="") as f:
            require(list(csv.reader(f)) == [list(map(str, r)) for r in [HEADER, *pairs]], "与逐对表不符")
        report(rows, pairs)


if __name__ == "__main__":
    main()
