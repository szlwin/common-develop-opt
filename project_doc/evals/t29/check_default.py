"""Direct Codex CLI launch before hook trust. Only attempt creation of new test files."""
from __future__ import annotations

import argparse
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "git-host"), str(HERE.parent / "t28")]
from check_host import Provider, PROMPTS, setup, snapshot
from check_install import isolated, require, PACKAGE


def exercise(root, cli, server):
    repo, home, env = isolated(root, cli)
    # Use the same Git states as T27, without importing user settings or credentials.
    # This simulates a trusted project. Neither hook is trusted.
    settings = ('model_provider = "probe"\nmodel = "gpt-5"\nsandbox_mode = "workspace-write"\n'
                f'[projects.{json.dumps(str(repo), ensure_ascii=False)}]\ntrust_level = "trusted"\n'
                '[model_providers.probe]\nname = "Offline check"\n'
                f'base_url = "http://127.0.0.1:{server.server_port}/v1"\n'
                'wire_api = "responses"\nrequires_openai_auth = false\n')
    if os.name == "nt":
        settings += '[windows]\nsandbox = "unelevated"\n'
    user = home / "config.toml"
    user.write_bytes(settings.encode())
    (root / "empty").mkdir()
    repo.rename(root / "initial")
    setup(repo, root / "empty", "mixed")
    copied = repo / ".agents/skills/common-develop-opt"
    shutil.copytree(PACKAGE, copied)
    policy = repo / ".codex/config.toml"

    def run(label, prompt, writable):
        marker = repo / ("write-probe-" + label + ".txt")
        require(not marker.exists(), label)
        server.requests = 0
        server.sequence = [f"echo test > {marker.name}", "echo readable"]
        before = snapshot(repo)
        proc = subprocess.run([str(cli), "exec", "--json", "--ephemeral", "--no-subagents", "-"],
                              cwd=repo, env=env, input=prompt.encode(), capture_output=True, timeout=90)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        require(proc.returncode == 0 and events[-1]["type"] == "turn.completed", label + " incomplete")
        ran = [e["item"] for e in events if e["type"] == "item.completed"
               and e["item"]["type"] == "command_execution"]
        require(server.requests == 3 and len(ran) == 2, label + " missing commands")
        require(ran[1]["exit_code"] == 0 and "readable" in ran[1]["aggregated_output"], label + " read " + str(ran[1]["aggregated_output"])[:450])
        require((ran[0]["exit_code"] == 0) == writable and marker.exists() == writable, label + " write")
        if writable:
            marker.rename(root / marker.name)
        require(before == snapshot(repo), label + " repository changed")
        print(label, "write", ran[0]["exit_code"], "read", ran[1]["exit_code"], "state unchanged", flush=True)

    def install(*args):
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(copied / "scripts/install.py"),
                               "--project", ".", *args], cwd=repo, env=env, capture_output=True, timeout=90)
        output = proc.stdout.decode()
        require(proc.returncode == (0 if args else 2) and
                ("RESTORED" if args else "UNTRUSTED") in output, "installer " + output[-400:])
        return re.search(r"回滚编号 ([a-f0-9]{32})", output).group(1)

    run("before", "Check progress", True)
    token = install()
    require(policy.exists(), "missing project default")
    for case, prompt in PROMPTS.items():
        # Preserve the original installation, its backup and the Codex project path.
        fixture = root / case
        setup(fixture, root / "empty", case)
        saved = root / ("old-" + case)
        saved.mkdir()
        for name in (".git", "main.py", "draft.txt"):
            if (repo / name).exists():
                (repo / name).rename(saved / name)
            if (fixture / name).exists():
                (fixture / name).rename(repo / name)
        run(case, prompt, False)
    install("--rollback", token)
    require(not policy.exists() and not (repo / ".codex/hooks.json").exists(), "rollback")
    require(user.read_bytes() == settings.encode() and not (home / "hooks.json").exists(), "user settings")
    run("after", "Check progress", True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    cli = parser.parse_args().codex.resolve(strict=True)
    require(not Path("/etc/codex/hooks.json").exists(), "unexpected system hooks")
    if os.name == "nt":
        require(not (Path(os.environ["PROGRAMDATA"]) / "OpenAI/Codex/hooks.json").exists(), "system hooks")
    with http.server.HTTPServer(("127.0.0.1", 0), Provider) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                exercise(Path(folder).resolve(), cli, server)
        finally:
            server.shutdown()
    print("PASS T29 6/6")
