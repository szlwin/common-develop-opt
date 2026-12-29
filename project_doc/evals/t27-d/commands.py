"""用 T27-D 原件复核逐例表，按事件顺序导出脱敏命令。不会执行记录中的命令。"""
import argparse
import csv
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "t26-c"))
from audit import inspect, rows
from check_run import require
from records import TRACE, WORKSPACE, public_text, sha


def extract(package, iteration):
    with (ROOT / "observed.csv").open(encoding="utf-8", newline="") as handle:
        saved = list(csv.reader(handle))[1:]
    results = list(rows(package, iteration))
    require(saved == [list(map(str, row)) for row in results], "原件与留存判定不一致")
    entry = (package / "SKILL.md").read_text(encoding="utf-8")
    for name, group, _, source, _, count, _, _, _, _, digest, _ in results:
        require(source != "incomplete", name + " 未完成")
        raw = (iteration / name / TRACE).read_bytes()
        require(sha(raw) == digest, name + " 事件摘要不符")
        items = inspect(raw, entry, name)[2]
        require(len(items) == count, name + " 命令数不符")
        paths = {}
        for number, item in enumerate(items, 1):
            command = WORKSPACE.sub(lambda m: paths.setdefault(m[0], f"/run-{len(paths)+1}/workspace"),
                                    item["command"])
            command = re.sub(r"/(?:Users|home)/[\w.-]+/(?=\.codex/skills/common-develop-opt/)", "/local/", command)
            yield name, group, number, item["exit_code"], public_text(command)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("iteration", type=Path)
    args = parser.parse_args()
    commands = list(extract(args.package, args.iteration))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case_id", "group", "event", "exit_code", "command"))
    writer.writerows(commands)
