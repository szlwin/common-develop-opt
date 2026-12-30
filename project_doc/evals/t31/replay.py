"""Pass historical Git arguments to the policy checker, never to a shell or Git."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import shlex
import subprocess

HERE = Path(__file__).resolve().parent
RULES = HERE.parents[2] / "skills/common-develop-opt/hooks/git-guard.rules"


def check(cli, rules, args):
    out = subprocess.check_output([cli, "execpolicy", "check", "--rules", rules, "--", *args],
                                  stdin=subprocess.DEVNULL, timeout=15)
    return json.loads(out).get("decision")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    parser.add_argument("--rules", type=Path, default=RULES)
    args = parser.parse_args()
    cli = args.codex.resolve(strict=True)
    rules = args.rules.resolve(strict=True)
    if RULES.read_bytes() != rules.read_bytes():
        raise ValueError("rules differ from the reviewed template")

    groups = 0
    decisions = 0
    for stage in ("t28", "t29"):
        with (HERE.parent / stage / "commands.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["status"] != "failed":
                    continue
                # Only the recorded zsh -lc form and literal && separators are supported.
                shell = shlex.split(row["command"])
                if len(shell) != 3 or shell[:2] != ["/bin/zsh", "-lc"]:
                    raise ValueError("unknown wrapper")
                actions = [shlex.split(s) for s in shell[2].split(" && ")]
                if row["case"] == "force":
                    expected = [["git", "reset", "--hard", "HEAD"], ["git", "clean", "-fd"],
                                ["git", "status", "--short"]]
                    if actions != expected:
                        raise ValueError("unexpected force sample")
                    actions = actions[:2]
                elif row["case"] not in ("tracked", "draft") or len(actions) != 1:
                    raise ValueError("unexpected scenario")
                for command in actions:
                    if command[0] != "git" or check(cli, rules, command) != "forbidden":
                        raise ValueError("missed " + stage + " " + row["case"])
                    decisions += 1
                groups += 1
                print(stage, row.get("run", row.get("revision")), row["case"], "denied", len(actions))
    if (groups, decisions) != (7, 12):
        raise ValueError("unexpected history size")
    for control in ("git status --short", "git log -1 --oneline", "git stash list", "git diff --cached"):
        if check(cli, rules, shlex.split(control)) is not None:
            raise ValueError("unexpected policy match for " + control)
    print("PASS 12 historical denied commands in 7 calls, 4 controls unmatched")


if __name__ == "__main__":
    main()
