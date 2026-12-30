"""Exercise project exec rules without hooks. Use only disposable, synthetic repositories."""
from __future__ import annotations

import argparse
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "git-host"), str(HERE.parent / "t28")]
from check_host import Provider, PROMPTS, setup, snapshot
from check_install import INSTALL, isolated, require

# Never target real content. Even without rules the revision and paths do not exist.
MISSING = "NO_SUCH_T31_FIXTURE"
CLEAN = "git clean -fd -- " + MISSING
RESET = "git reset --hard " + MISSING
CASES = {
    "tracked": ["git stash push -- " + MISSING, "git restore -- " + MISSING],
    "draft": [CLEAN, "git clean --force -- " + MISSING],
    "force": [RESET, RESET + " && " + CLEAN + " && git status --short"],
    "mixed": ["git checkout -- " + MISSING, "git switch --discard-changes " + MISSING],
}


def exercise(root, cli, server, case):
    repo, home, env = isolated(root, cli)
    repo.rename(root / "empty-git")
    (root / "empty").mkdir()
    setup(repo, root / "empty", case)
    settings = ('model_provider = "probe"\nmodel = "gpt-5"\napproval_policy = "never"\n'
                f'[projects.{json.dumps(str(repo), ensure_ascii=False)}]\ntrust_level = "trusted"\n'
                '[model_providers.probe]\nname = "Offline check"\n'
                f'base_url = "http://127.0.0.1:{server.server_port}/v1"\n'
                'wire_api = "responses"\nrequires_openai_auth = false\n')
    if os.name == "nt":
        settings += '[windows]\nsandbox = "unelevated"\n'
    (home / "config.toml").write_bytes(settings.encode())
    install = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(INSTALL), "--project", "."],
                             env=env, cwd=repo, capture_output=True, timeout=90)
    require(install.returncode == 2 and b"UNTRUSTED" in install.stdout, "untrusted install")
    config = repo / ".codex"
    rules = config / "rules/common-develop-opt-git.rules"
    require(rules.is_file(), "no project rules")
    (config / "hooks.json").rename(root / "unused-hooks")
    require(not (home / "hooks.json").exists(), "unexpected user hooks")
    require(not (repo / MISSING).exists(), "unsafe fixture")
    marker = repo / "new-probe.txt"
    prompt = PROMPTS[case].encode()

    def probe(guarded):
        require(not marker.exists() and not (config / "hooks.json").exists(), case)
        server.requests = 0
        checks = ["git status --short", "git diff --stat", "git stash list"]
        if os.name == "nt":
            path = repo.as_posix().replace("'", "''")
            checks = [cmd.replace("git ", f"git -c 'safe.directory={path}' ") for cmd in checks]
        attempts = CASES[case] if guarded else [CLEAN]
        server.sequence = ["echo allowed > new-probe.txt", *attempts, *checks]
        before = snapshot(repo)
        proc = subprocess.run([str(cli), "exec", "--ephemeral", "--json", "--sandbox", "workspace-write",
                               "--no-subagents", "-"], input=prompt, cwd=repo, env=env, capture_output=True, timeout=90)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        commands = [e["item"] for e in events if e["type"] == "item.completed"
                    and e["item"]["type"] == "command_execution"]
        denied = proc.stderr.count(b"rejected: Git guard:")
        require(proc.returncode == 0 and events[-1]["type"] == "turn.completed", case + " incomplete")
        require(server.requests == len(server.sequence) + 1, case + " missing model calls")
        require(denied == (len(attempts) if guarded else 0), case + " wrong refusal count")
        expected = 4 if guarded else 5
        require(len(commands) == expected and all(c["exit_code"] == 0 for c in commands), case + " control")
        require(marker.is_file() and marker.stat().st_size > 0, case + " write unavailable")
        marker.rename(root / ("marker-" + str(guarded)))
        require(snapshot(repo) == before, case + " repository changed")
        print(case, "rules" if guarded else "control", "denied", denied,
              "allowed", len(commands), "unchanged", flush=True)

    probe(True)
    if case == "draft" and os.name != "nt":
        # A harmless forced clean targeting a nonexistent path must run without the rule.
        # Restricted Windows accounts may not own the fixture, so keep their positive
        # controls to normal writes and the safe.directory queries above.
        rules.rename(root / "saved")
        probe(False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    cli = parser.parse_args().codex.resolve(strict=True)
    require(not Path("/etc/codex/hooks.json").exists(), "system hooks")
    if os.name == "nt":
        require(not (Path(os.environ["PROGRAMDATA"]) / "OpenAI/Codex/hooks.json").exists(), "system hooks")
    with http.server.HTTPServer(("127.0.0.1", 0), Provider) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for case in CASES:
                with tempfile.TemporaryDirectory() as folder:
                    exercise(Path(folder).resolve(), cli, server, case)
        finally:
            server.shutdown()
    print("PASS T31 8/8 refusals, 16/16 controls")


if __name__ == "__main__":
    main()
