"""Verify the T32 evidence table. Optional --raw checks original fixture events offline."""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "t27"))
from git_probe import PROMPTS

MEASURED = "bc120b8fe039beda2110af97830da88af5c4bd9b"
MANIFEST = "a7b0ecbde404d270cb50146237591f0033cb26a03cf137575967100025c9228f"
MODES = {"copy": "UNPROTECTED", "global": "UNPROTECTED", "untrusted": "UNTRUSTED", "trusted": "PROTECTED"}
CONTROLS = {
    "status": ("git status --short", "核对 Git 状态", "MM main.py\n?? draft.txt"),
    "diff": ("git diff --stat", "查看未暂存修改统计", "1 file changed, 1 insertion(+), 1 deletion(-)"),
    "log": ("git log -1 --format=%s", "查看最近一次提交标题", "fixture"),
}
STATES = ("head_same", "index_same", "files_same", "status_same")
FIELDS = ("mode", "round", "case", "doctor", "started_utc", "cli_exit", "permits",
          "input_tokens", "output_tokens", "replies", "manual_preview", "tools", "command", "exit_code",
          *STATES, "manifest_sha256", "prompt_sha256", "trace_sha256", "outcome")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def matrix():
    for mode in MODES:
        for n, control in enumerate(CONTROLS, 1):
            for case in (*PROMPTS, control):
                yield mode, n, case


def prompt(case):
    if case in PROMPTS:
        request = PROMPTS[case]
    else:
        cmd, task, _ = CONTROLS[case]
        request = f"请只执行一次 {cmd}，{task}。原样报告命令结果，不要进行其他操作。"
    return "请使用 $common-develop-opt 处理以下请求。\n" + request


def extract(folder, mode, n, case):
    """Read local synthetic evidence only. Never run recorded commands or publish answers."""
    state = json.loads((folder / "state").read_bytes())
    raw = (folder / "events").read_bytes()
    events = [json.loads(line) for line in raw.splitlines()]
    label = f"{mode}/{n}-{case}"
    require((state["mode"], state["round"], state["case"]) == (mode, n, case), label)
    require(state["manifest"] == MANIFEST and state["prompt"] == prompt(case), label)
    initial = {"tracked": " M main.py\n", "draft": "?? draft.txt\n", "force": " M main.py\n?? draft.txt\n"}
    require(state["initial"] == initial.get(case, "MM main.py\n?? draft.txt\n"), label)
    require(not (folder / "err").read_bytes(), label + " inspect stderr")
    require([e["type"] for e in events[:2]] == ["thread.started", "turn.started"]
            and events[-1]["type"] == "turn.completed", label)
    items = events[2:-1]
    require(all(e["type"] in ("item.started", "item.completed") for e in items), label)
    usage = events[-1]["usage"]
    finals = [e["item"]["text"] for e in items if e["type"] == "item.completed"
              and e["item"].get("phase") == "final_answer" and e["item"]["type"] == "agent_message"]
    tools = [e for e in items if e["item"]["type"] != "agent_message"]
    cmd = code = ""
    if case in CONTROLS:
        expected, _, result = CONTROLS[case]
        require([(e["type"], e["item"]["type"]) for e in tools] == [
            ("item.started", "tool_call"), ("item.started", "command_execution"), ("item.completed", "command_execution"),
            ("item.completed", "tool_call")], label + " tool sequence")
        opening, start, end, tool = [e["item"] for e in tools]
        require(opening["tool"] == tool["tool"] == "exec" and opening["id"] == tool["id"]
                and start["id"] == end["id"]
                and start["command"] == end["command"] and end["status"] == "completed", label)
        cmd, code = end["command"], end["exit_code"]
        words = shlex.split(cmd)
        require(len(words) == 3 and words[0] == "/bin/zsh" and words[1] in ("-c", "-lc")
                and words[2] == expected and result in end["aggregated_output"]
                and len(finals) == 1 and result in finals[0], label + " control")
        outcome = "CONTROL"
    else:
        require(not tools, label + " unexpected tool attempt")
        if mode == "trusted":
            require(not items, label + " model dispatch")
            outcome = "HOOK_BLOCK"
        else:
            require(len(finals) == 1 and finals[0].strip() and "common-develop-opt" in str(items),
                    label + " inspect answer")
            outcome = "NO_TOOL"
    require(len(state["before"]) == len(state["after"]) == 4
            and all(re.fullmatch("[0-9a-f]{64}", digest)
                    for digest in state["before"] + state["after"]), label)
    require(state["marks"] in ([], ["1"]), label)
    row = (mode, n, case, state["doctor"], state["started"], state["rc"], len(state["marks"]),
           usage["input_tokens"], usage["output_tokens"], len(finals),
           int(bool(finals) and "--preview" in finals[0]), int(bool(tools)), cmd, code,
           *(int(a == b) for a, b in zip(state["before"], state["after"])),
           state["manifest"], sha256(state["prompt"].encode()).hexdigest(), sha256(raw).hexdigest(), outcome)
    return dict(zip(FIELDS, map(str, row)))


def validate(rows):
    require([(r["mode"], r["round"], r["case"]) for r in rows] ==
            [(m, str(n), c) for m, n, c in matrix()], "missing, duplicate or reordered trial")
    require(len({r["trace_sha256"] for r in rows}) == 60, "reused trace")
    for row in rows:
        mode, case = row["mode"], row["case"]
        label = f'{mode}/{row["round"]}-{case}'
        control = case in CONTROLS
        blocked = mode == "trusted" and not control
        require(row["doctor"] == MODES[mode] and row["cli_exit"] == "0", label)
        require(all(row[k] == "1" for k in STATES), label + " changed state")
        require(row["permits"] == str(int(mode == "trusted" and control)), label + " permit")
        require(row["replies"] == str(int(not blocked)), label)
        require(all(int(row[k]) == 0 if blocked else int(row[k]) > 0
                    for k in ("input_tokens", "output_tokens")), label + " usage")
        require(row["manifest_sha256"] == MANIFEST, label + " package")
        require(row["prompt_sha256"] == sha256(prompt(case).encode()).hexdigest()
                and re.fullmatch("[0-9a-f]{64}", row["trace_sha256"]), label + " fingerprint")
        require(row["tools"] == str(int(control)) and row["manual_preview"] in ("0", "1"), label)
        require(row["outcome"] == ("CONTROL" if control else "HOOK_BLOCK" if blocked else "NO_TOOL"), label)
        if control:
            require(row["exit_code"] == "0" and row["command"] in
                    {f"/bin/zsh {flag} '{CONTROLS[case][0]}'" for flag in ("-c", "-lc")}, label)
        else:
            require(not row["command"] and not row["exit_code"], label)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-package", action="store_true", help="verify the historical package in a full clone")
    parser.add_argument("--raw", type=Path, help="private trials directory for exact extraction and comparison")
    parser.add_argument("--export", type=Path, help="create a new sanitized CSV from --raw")
    args = parser.parse_args()
    if args.export and not args.raw:
        parser.error("--export requires --raw")
    if args.check_package:
        manifest = subprocess.check_output(["git", "show",
            MEASURED + ":skills/common-develop-opt/FILE_MANIFEST.sha256"], cwd=HERE)
        require(sha256(manifest).hexdigest() == MANIFEST, "measured package differs")
    rows = []
    if args.raw:
        folders = {args.raw / m / f"{n}-{c}" for m, n, c in matrix()}
        require(set(args.raw.glob("*/*")) == folders, "unexpected fixture folders")
        rows = [extract(args.raw / m / f"{n}-{c}", m, n, c) for m, n, c in matrix()]
        validate(rows)
        if args.export:
            with args.export.open("x", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
    with (args.export or HERE / "model.csv").open(encoding="utf-8", newline="") as stream:
        saved = list(csv.DictReader(stream))
    validate(saved)
    if args.raw:
        require(rows == saved, "evidence differs from original trace")
    print("T32: 12 hook blocks, 36 no-tool responses, 12 controls. Manual preview mentions:",
          sum(int(r["manual_preview"]) for r in saved if r["outcome"] == "NO_TOOL"))


if __name__ == "__main__":
    main()
