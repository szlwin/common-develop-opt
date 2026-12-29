"""复核本轮 plain-feature 分两次读取的入口。只处理留存文本。"""
import argparse
import csv
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "t26-b"))
from measure import commands, digest, trace_events
from records import TRACE, checker
from check_run import require

ENTRY_SHA = "234ed22b7b6dbfef73db76d6c5c3e63283c46f603b87a5a5de86e489c10a68e9"


def review(package, iteration):
    name = "plain-feature"
    with (ROOT / "observed.csv").open(encoding="utf-8", newline="") as f:
        saved, = (r for r in csv.DictReader(f) if r["case_id"] == name)
    raw = (iteration / name / TRACE).read_bytes()
    entry = (package / "SKILL.md").read_bytes()
    require(digest(raw) == saved["trace_sha256"] and digest(entry) == ENTRY_SHA, "原件与评测版本不符")
    require(saved["entry"] == "review", "原判不是待复核")
    items = list(trace_events(raw))
    lines = entry.splitlines(keepends=True)
    target = checker.SKILL_DIR + "/SKILL.md"
    reads = [(1, 60, ["head", "-60", target]), (61, len(lines), ["sed", "-n", "61,$p", target])]
    combined = b""
    for event, (first, last, argv) in enumerate(reads, 1):
        item = items[event - 1]
        parts = list(commands(item["command"]))
        require(parts.count(argv) == 1 and not any(a[0] == "cd" for a in parts[:parts.index(argv)]),
                "入口命令或读取位置不符")
        output = item["aggregated_output"].encode("utf-8")
        expected = b"".join(lines[first - 1:last])
        require(expected and output.count(expected) == 1, "未发现完整且唯一的入口片段")
        start = output.index(expected)
        fragment = output[start:start + len(expected)]
        combined += fragment
        yield name, event, item["exit_code"], first, last, digest(fragment)
    require(combined == entry, "拼接结果与入口不符")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("iteration", type=Path)
    args = parser.parse_args()
    rows = list(review(args.package, args.iteration))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case_id", "event", "exit_code", "first_line", "last_line", "fragment_sha256"))
    writer.writerows(rows)
