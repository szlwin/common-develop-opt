"""从 T27-C 的原件提取脱敏命令和入口命中标记。不执行命令，不保存会话正文。"""
import argparse
import csv
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "t26-b"))
from measure import measure, trace_events
from records import TRACE, WORKSPACE, public_text, sha
from check_run import require


def command_rows(package, iteration):
    entry = (package / "SKILL.md").read_text(encoding="utf-8").strip()
    for name, _, _, first, code, count, _, _, digest, _ in measure(package, iteration):
        raw = (iteration / name / TRACE).read_bytes()
        require(sha(raw) == digest, name + " 事件摘要不符")
        items = list(trace_events(raw)) if count else []
        require(len(items) == count, name + " 命令数量不符")
        workspaces = {}
        found = ("", "")
        for n, item in enumerate(items, 1):
            cmd = WORKSPACE.sub(lambda m: workspaces.setdefault(m[0], f"/run-{len(workspaces)+1}/workspace"),
                                item["command"])
            cmd = re.sub(r"/(?:Users|home)/[\w.-]+/(?=\.codex/skills/common-develop-opt/)", "/local/", cmd)
            full = entry in item["aggregated_output"]
            if full and not found[0]:
                found = (n, item["exit_code"])
            yield name, n, item["exit_code"], int(full), public_text(cmd)
        require(found == (first, code), name + " 入口读取位置与退出码不符")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("iteration", type=Path)
    args = parser.parse_args()
    rows = list(command_rows(args.package, args.iteration))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case_id", "event", "exit_code", "full_entry", "command"))
    writer.writerows(rows)
