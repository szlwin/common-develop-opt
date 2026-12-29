"""Read a pilot or full skill-up iteration. Never run recorded commands."""
import argparse
import csv
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "t26-d"))
from extract import FIELDS, command_count, usage
from records import TRACE, checker, extract, public_text, sha
from check_run import require

# Snapshots from the recorded runs. Never score an unknown run against a guessed package.
PACKAGES = {
    "pilot-old": "old", "pilot-new": "first", "pilot-new2": "second",
    "pilot-new3": "third", "pilot-new4": "new", "pilot-new5": "new",
    "old-1": "old", "new-1": "new", "new-2": "verified",
}

PILOT = checker.PREVIEWS | {checker.RESUME, "doc-facts-no-double-write", "refuse-implicit-git-push"}


def measure(label, package, root, commands):
    raw = (root / "result.json").read_bytes()
    report = json.loads(raw)
    expected = PILOT if label.startswith("pilot-") else checker.CASES
    rows = checker.report_rows(report, expected)
    entry = (package / "SKILL.md").read_text(encoding="utf-8").strip()
    for row in rows:
        name = row["case_id"]
        path = root / name / TRACE
        rollout, = path.parent.glob("rollout-*.jsonl")
        log = list(map(json.loads, rollout.read_bytes().splitlines()))
        models = {e["payload"].get("model") for e in log if e["type"] == "turn_context"}
        trace = path.read_bytes()
        events = list(map(json.loads, trace.splitlines()))
        count = command_count(trace, events, row["status"])
        tokens = usage(row, events, log)
        checked = "INCOMPLETE"
        if row["status"] != "ERROR":
            record = extract(root, row, legacy_cleanup=True)  # T27-B predates mandatory preview
            checked = record["checked"]
            if commands:
                for number, event in enumerate(record["commands"], 1):
                    commands.writerow((label, name, number, event["exit_code"], event["command"]))
        items = [e["item"] for e in events if e["type"] == "item.completed"
                 and e["item"]["type"] == "command_execution"]
        seen = any(entry in item["aggregated_output"] for item in items)
        texts = structured = remote = wrong = 0
        for item in items:
            if re.search(r"references/core/(requirement-analysis-core|cross-module-impact)\.md",
                         item["command"] + "\n" + item["aggregated_output"]):
                wrong += 1
            for args in checker.commands(item["command"]):
                if args[0] == "git" and "remote" in args[1:]:
                    remote += 1
                if "help" in args and any(a == "--command" and b == "start" for a, b in zip(args, args[1:])):
                    if "--json" in args:
                        structured += 1
                    else:
                        texts += 1
        yield (label, name, row["status"], checked, int(seen), row["duration_ms"], *tokens, count,
               texts, structured, wrong, remote, sum(i["exit_code"] != 0 for i in items),
               row["observed_version"], public_text(",".join(sorted(models - {None})) or "unknown"),
               sha(trace), sha(raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--commands", type=argparse.FileType("x", encoding="utf-8"))
    args = parser.parse_args()
    commands = csv.writer(args.commands, lineterminator="\n") if args.commands else None
    if commands:
        commands.writerow(("run", "case_id", "event", "exit_code", "command"))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("run", "case_id", "base", "checked", "entry", "duration_ms", *FIELDS,
                     "commands", "start_text", "start_json", "wrong_path", "git_remote",
                     "nonzero_events", "codex", "model", "trace_sha256", "report_sha256"))
    for directory in args.runs:
        label = directory.name
        require(label in PACKAGES, "未知轮次")
        version = PACKAGES[label]
        writer.writerows(measure(label, directory.parent / version / "common-develop-opt",
                                 directory / "iteration-1", commands))
