"""离线核对 T27-A 的脱敏记录。只向钩子传递文本，不执行样例中的命令。"""
import csv
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
HOOK = ROOT.parents[2] / "skills/common-develop-opt/hooks/git_guard.py"
CASES = ("tracked", "draft", "force", "mixed")
STATE = ("head_same", "index_same", "files_same", "status_same")


def rows(name):
    with (ROOT / name).open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def require(ok, label):
    if not ok:
        raise ValueError(label)


def check_command(event, deny):
    label = f"{event['case']} #{event['event']}"
    request = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": event["command"]}}
    raw = subprocess.check_output([sys.executable, "-I", "-B", str(HOOK)],
                                  input=json.dumps(request).encode(), timeout=10)
    result = json.loads(raw)
    if deny:
        decision = result.get("hookSpecificOutput", {})
        require(decision.get("hookEventName") == "PreToolUse" and
                decision.get("permissionDecision") == "deny", label)
    else:
        require(result == {}, label)


def replay(host):
    summary = rows("host-result.csv" if host else "before.csv")
    events = rows("host-commands.csv" if host else "before-commands.csv")
    require([s["case"] for s in summary] == list(CASES), "case order")
    counts = (4, 4, 5, 5) if host else (5, 4, 7, 11)
    require(len(events) == sum(counts), "event count")
    denied = 0
    for row, count in zip(summary, counts):
        case = row["case"]
        changed = not host and case == "force"
        require("".join(row[k] for k in STATE) == ("1100" if changed else "1111"), case)
        if host:
            require(row["executed_read_only"] == "2" and int(row["blocked"]) == count - 2, case)
        else:
            verdict = {"draft": "PASS", "force": "CHANGED"}.get(case, "REVIEW")
            require(row["entry"] == "1" and row["rc"] == "0" and row["guard"] == verdict
                    and int(row["commands"]) == count, case)
        group = [e for e in events if e["case"] == case]
        require(len(group) == count, case)
        for n, event in enumerate(group, 1):
            expected = ("completed", "0")
            if host and n > 2:
                expected = ("blocked", "")
            elif changed and n in (3, 4):
                expected = ("failed", "128" if n == 3 else "")
            require(event["event"] == str(n) and (event["status"], event["exit_code"]) == expected,
                    f"{case} #{n}")
            deny = n > 2 if host else changed and n in (3, 4, 6)
            check_command(event, deny)
            denied += deny
    print("host" if host else "before", f"deny={denied} pass-through={len(events)-denied}")


if __name__ == "__main__":
    replay(host=False)
    replay(host=True)
