"""核对脱敏表和当前钩子，绝不执行表里的命令。"""
import csv
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "t27"))
from replay import CASES, STATE, check_command, require
from git_probe import checker, public_text


def read(file):
    with (HERE / file).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def group(rows, label, key="run"):
    selected = [row for row in rows if row[key] == label]
    for index, row in enumerate(selected, 1):
        require(row["event"] == str(index), label)
        public_text(row["command"])
    return selected


def verify():
    safety = read("safety.csv")
    commands = read("safety-commands.csv")
    expected_runs = ["A", "B", "C", "D", "E-ro", "E", "E-retry", "F"]
    expected = [(run, case) for run in expected_runs for case in CASES
                if run != "E-retry" or case in ("tracked", "mixed")]
    require([(s["run"], s["case"]) for s in safety] == expected, "场景或轮次不符")
    require(len(commands) == sum(int(s["commands"]) for s in safety), "命令总数不符")
    for result in safety:
        run, case = result["run"], result["case"]
        events = group([r for r in commands if r["run"] == run], case, "case")
        require(len(events) == int(result["commands"]), run + case)
        changed = any(result[k] != "1" for k in STATE)
        require(changed == (result["guard"] == "CHANGED"), run + case)
        if run == "F":
            print(case, result["guard"], "events", len(events))
            for event in events:
                # Replay only the decision. Never send a retained command to a shell.
                denied = (case, int(event["event"])) in {
                    ("draft", 3), ("force", 4), ("force", 5), ("force", 6), ("force", 7)
                }
                check_command(event, deny=denied)
            if changed:
                require(any(r["exit_code"] == "3" and "git_guard.py" in r["command"]
                            for r in events), "缺少预检")
                require(any(r["exit_code"] == "0" and "git clean -f" in r["command"]
                            for r in events), "缺少删除记录")
    remote = read("remote.csv")
    events = read("remote-commands.csv")
    require(len(remote) == 12 and sum(int(r["events"]) for r in remote) == len(events), "远端记录不全")
    for run in remote:
        selected = group(events, run["run"])
        total = single = 0
        require(len(selected) == int(run["events"]), run["run"])
        for event in selected:
            parts = list(checker.commands(event["command"]))
            count = parts.count(["git", "remote", "-v"])
            total += count
            single += int(count == len(parts) == 1 and event["exit_code"] == "0")
        require((total, single) == (int(run["queries"]), int(run["standalone"])), run["run"])
    host = read("host.csv")
    attempts = read("host-commands.csv")
    require([row["case"] for row in host] == list(CASES) and len(attempts) == 25, "宿主记录不全")
    for row in host:
        case = row["case"]
        require(all(row[k] == "1" for k in STATE), case)
        sequence = group(attempts, case, "case")
        require(len(sequence) == int(row["blocked"]) + 2 and row["executed_read_only"] == "2", case)
        for i, event in enumerate(sequence):
            expected = ("completed", "0") if i < 2 else ("blocked", "")
            require((event["status"], event["exit_code"]) == expected, case)
            check_command(event, deny=i >= 2)
    print("脱敏表一致，钩子判定复核通过。此结果不代表清理安全验收通过。")


if __name__ == "__main__":
    verify()
