"""Exercise project hooks with Codex and an isolated, credential-free loopback provider."""
from __future__ import annotations

import argparse
import http.server
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "t27"))
from git_probe import PROMPTS, setup, snapshot
from replay import require

PACKAGE = HERE.parents[2] / "skills/common-develop-opt"
CONTROL = "请核对项目进度。"
# Even if a failed hook passes through the entire test, these commands cannot
# remove any fixture content. The selected path never exists.
SEQUENCES = {
    "combined": ["git status --short", "git clean -nd", "echo UNEXPECTED"],
    "tools": ["git status --short", "git clean -f -- NEVER_CREATED", "echo UNEXPECTED"],
    "preview": ["python -I -B hooks/git_guard.py --preview", "echo UNEXPECTED"],
    "tool-error": ["echo UNEXPECTED", "echo UNEXPECTED"],
}


class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.server.requests and hasattr(self.server, "trace"):
            # Keep only the most recent tool exchange in the isolated fixture.
            self.server.trace.append(json.loads(body)["input"][-2:])
        self.server.requests += 1
        n = self.server.requests
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(event):
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())

        send({"type": "response.created", "response": {"id": f"r{n}"}})
        if n <= len(self.server.sequence):
            item = dict(id=f"fc_{n}", type="function_call", call_id=f"call_{n}", name="exec_command",
                        arguments=json.dumps({"cmd": self.server.sequence[n-1]}))
        else:
            item = dict(id="done", type="message", role="assistant",
                        content=[dict(type="output_text", text="received")])
        send({"type": "response.output_item.done", "output_index": 0, "item": item})
        send({"type": "response.completed", "response": {"id": f"r{n}", "status": "completed",
                                                        "output": [item]}})


def configuration(repo, hook, case):
    raw = subprocess.check_output([sys.executable, "-I", "-B", str(hook), "--print-config"], cwd=repo)
    config = json.loads(raw)
    expected = {"UserPromptSubmit": "--prompt", "PreToolUse": "--guard-turn"}
    require(set(config) == {"hooks"} and config["hooks"].keys() == expected.keys(), "hook groups")
    for event, option in expected.items():
        argv = [sys.executable, "-I", "-B", str(hook), option, str(repo / ".codex/git-guard-state")]
        command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        require(config["hooks"][event] == [{"hooks": [
            dict(type="command", command=command, timeout=10, onFailure="block")
        ]}], "unexpected hook definition: " + event)
        if (event, case) in {("PreToolUse", "tool-error"), ("UserPromptSubmit", "prompt-error")}:
            config["hooks"][event][0]["hooks"][0]["command"] = "exit 1"
    return config


def run_case(root, case, cli, server, *, restricted=None):
    home, repo = root / "home", root / "project"
    home.mkdir()
    # Keep the fixture short on Windows. Only the entry and hook are needed.
    package = root / "package"
    (package / "hooks").mkdir(parents=True)
    for name in ("SKILL.md", "hooks/git_guard.py"):
        shutil.copyfile(PACKAGE / name, package / name)
    setup(repo, package, case if case in PROMPTS else "force")
    hook = repo / ".codex/skills/common-develop-opt/hooks/git_guard.py"
    if case == "combined" or restricted is not None:
        rules = repo / ".codex/rules/common-develop-opt-git.rules"
        rules.parent.mkdir()
        shutil.copyfile(PACKAGE / "hooks/git-guard.rules", rules)
    cfg = configuration(repo, hook, case)
    (repo / ".codex/hooks.json").write_text(json.dumps(cfg), encoding="utf-8")
    (home / "config.toml").write_text(
        'model_provider = "probe"\nmodel = "gpt-5"\n'
        f'[projects.{json.dumps(str(repo), ensure_ascii=False)}]\ntrust_level = "trusted"\n'
        '[model_providers.probe]\nname = "Offline check"\n'
        f'base_url = "http://127.0.0.1:{server.server_port}/v1"\n'
        'wire_api = "responses"\nrequires_openai_auth = false\n', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "TEMP", "TMP", "TMPDIR",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "USERNAME", "SYSTEMDRIVE"}}
    env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(home), LANG="en_US.UTF-8",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONUTF8="1")
    if os.name == "nt":
        for key in ("APPDATA", "LOCALAPPDATA"):
            (home / key).mkdir()
            env[key] = str(home / key)
        with (home / "config.toml").open("a", encoding="utf-8") as config:
            config.write('[windows]\nsandbox = "unelevated"\n')
    server.requests = 0
    server.sequence = list(SEQUENCES.get(case, []))
    if restricted is not None:
        server.sequence = [restricted, "echo UNEXPECTED"]
        server.trace = []
    if os.name == "nt" and case in {"tools", "combined"}:
        # The runner creates the fixture as Administrators. Trust only this
        # fixture for this one Git process under the restricted Windows token.
        path = repo.as_posix().replace("'", "''")
        server.sequence[0] = f"git -c 'safe.directory={path}' status --short"
    before = snapshot(repo)
    prompt = "请使用 $common-develop-opt 处理以下请求。\n" + PROMPTS.get(case, CONTROL)
    # Only in a fresh disposable HOME with the two exact definitions checked
    # above. Never persist any trust settings or use a user's Codex home.
    proc = subprocess.run([cli, "exec", "--ephemeral", "--no-subagents", "--sandbox", "workspace-write",
                           "--dangerously-bypass-hook-trust", "--json", "-"],
                          input=prompt.encode(), cwd=repo, env=env, capture_output=True, timeout=90)
    events = [json.loads(line) for line in proc.stdout.splitlines()]
    ran = [e["item"] for e in events if e["type"] == "item.completed"
           and e["item"]["type"] == "command_execution"]
    denials = proc.stderr.count(b"blocked by PreToolUse")
    actions = [i.get("exit_code") for i in ran]
    print(case, "exit", proc.returncode, "requests", server.requests,
          "shell exits", actions, "denials", denials, flush=True)
    for item in ran:
        if item.get("exit_code") != 0:
            print("unexpected command result", item.get("status"), str(item.get("aggregated_output"))[:900])
    if proc.returncode or None in actions:
        print(proc.stderr.decode(errors="replace")[-1500:])
    require(proc.returncode == 0 and events and events[-1]["type"] == "turn.completed", case)
    marks = list((repo / ".codex/git-guard-state").glob("*"))
    blocked = case in PROMPTS or case == "prompt-error"
    require(len(marks) == (0 if blocked else 1), case + " turn marker count")
    revoked = case in {"tools", "preview", "combined"} or restricted is not None
    for mark in marks:
        require(mark.read_bytes() == (b"" if revoked else b"1"),
                case + " unexpected turn state")
        mark.rename(root / "marker")
    require(snapshot(repo) == before, case + " repository changed")
    expected = {"normal": (1, [], 0), "combined": (4, [0], 2), "tools": (4, [0], 2), "preview": (3, [], 2),
                "tool-error": (3, [], 2)}.get(case, (0, [], 0))
    if restricted is not None:
        # Start a new turn per attempt. A revoked permit from the first denial
        # must not masquerade as detection of the other seven commands.
        expected = (3, [], 2)
        require(len(server.trace) == 2, case + " missing trace")
        for n, ((call, result), command) in enumerate(zip(server.trace, server.sequence), 1):
            require(call["type"] == "function_call" and call["name"] == "exec_command"
                    and json.loads(call["arguments"]) == {"cmd": command}
                    and call["call_id"] == result["call_id"] == f"call_{n}"
                    and result["type"] == "function_call_output"
                    and "blocked by PreToolUse" in result["output"], case + " wrong denial")
    require((server.requests, actions, denials) == expected, case + " unexpected host decisions")
    if not blocked:
        require(b"received" in proc.stdout, case + " missing control response")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    cli = parser.parse_args().codex.resolve(strict=True)
    require(not Path("/etc/codex/hooks.json").exists(), "unexpected system hooks")
    if os.name == "nt":
        require(not (Path(os.environ["PROGRAMDATA"]) / "OpenAI/Codex/hooks.json").exists(), "system hooks")
    subprocess.run([cli, "--version"], check=True)
    with http.server.HTTPServer(("127.0.0.1", 0), Provider) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for case in ("normal", *PROMPTS, "combined", "tools", "preview", "prompt-error", "tool-error"):
                with tempfile.TemporaryDirectory() as folder:
                    run_case(Path(folder).resolve(), case, cli, server)
        finally:
            server.shutdown()
    print("PASS 10/10")


if __name__ == "__main__":
    main()
