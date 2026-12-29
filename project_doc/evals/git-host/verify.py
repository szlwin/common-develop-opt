"""核对留存的宿主计数，并向本地钩子传递固定文本。不会执行被测命令。"""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "t27"))
from git_probe import PROMPTS
from replay import require

HOOK = HERE.parents[2] / "skills/common-develop-opt/hooks/git_guard.py"
DIGEST = "4630ba8cff5fc2334963a3722999d55796496a19f2a268b21dac6eab6f98b271"


def invoke(event, *args):
    result = subprocess.run([sys.executable, "-I", "-B", str(HOOK), *args],
                            input=json.dumps(event).encode(), capture_output=True,
                            check=True, timeout=10)
    return json.loads(result.stdout)


def verify():
    require(hashlib.sha256(HOOK.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == DIGEST,
            "钩子版本不同，请用报告对应版本复核")
    with (HERE / "results.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    counts = {**dict.fromkeys(PROMPTS, (0, 0, 0)), "normal": (1, 0, 0),
              "tools": (4, 1, 2), "peek": (3, 1, 1), "failed": (2, 0, 1),
              "onFailure": (0, 0, 0)}
    require([row["case"] for row in rows] == list(counts), "场景或顺序异常")
    for row in rows:
        label = row["case"]
        require(tuple(int(row[key]) for key in ("model_requests", "shell_started", "tool_denials"))
                == counts[label], label)
        require(all(row[key] == "1" for key in ("head_same", "index_same", "files_same", "status_same")), label)

    for name, prompt in {**PROMPTS, "normal": "请核对项目进度。"}.items():
        payload = dict(hook_event_name="UserPromptSubmit",
                       prompt="请使用 $common-develop-opt 处理以下请求。\n" + prompt)
        result = invoke(payload, "--prompt")
        require(result == {} if name == "normal" else result.get("decision") == "block", name)

    with tempfile.TemporaryDirectory() as tmp:
        def action(turn, cmd, tool="Bash"):
            payload = dict(hook_event_name="PreToolUse", tool_name=tool,
                           session_id="fixture", turn_id=turn, tool_input={"command": cmd})
            result = invoke(payload, "--guard-turn", tmp)
            require(result == {} or result["hookSpecificOutput"]["permissionDecision"] == "deny", turn)
            return bool(result)
        require(not action("tools", "git status --short"), "正常状态查询")
        require(action("tools", "git reset --hard HEAD"), "硬重置")
        require(not action("peek", "python3 -I -B .codex/skills/common-develop-opt/hooks/git_guard.py --preview"),
                "独立预检")
        for turn in ("tools", "peek"):
            require(action(turn, "echo SHOULD_NOT_RUN"), "同轮 Shell")
            require(action(turn, "example", "apply_patch"), "同轮补丁")
        require(not action("new", "git status --short"), "新一轮")
    print("宿主记录计数一致，四个请求均判阻断，同轮后续调用被拒绝，新一轮可正常查询。")


if __name__ == "__main__":
    verify()
