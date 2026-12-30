"""Exercise project exec rules without hooks. Use only disposable, synthetic repositories."""
from __future__ import annotations

import argparse
import http.server
import json
import os
import re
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


def verify_calls(trace, expected):
    """Match each command and its tool result before counting successful processes."""
    require(len(trace) == len(expected), "incomplete tool trace")
    for n, (exchange, (command, forbidden)) in enumerate(zip(trace, expected), 1):
        call_id = f"call_{n}"
        call, result = exchange
        require(call.get("type") == "function_call" and call.get("name") == "exec_command"
                and call.get("call_id") == call_id and json.loads(call["arguments"]) == {"cmd": command},
                call_id + " wrong command")
        require(result.get("type") == "function_call_output" and result.get("call_id") == call_id,
                call_id + " mismatched result")
        output = result["output"]
        if forbidden:
            require(output.startswith("exec_command failed:") and "rejected: Git guard:" in output,
                    call_id + " missing Git guard refusal")
        else:
            require("Process exited with code 0" in output.splitlines()
                    and "rejected: Git guard:" not in output, call_id + " control failed")


def check_mismatch(trace, expected):
    # Swap a refusal with a success without changing counts, IDs or process exits.
    altered = [[call, result.copy()] for call, result in trace]
    a, b = altered[1][1], altered[-1][1]
    a["output"], b["output"] = b["output"], a["output"]
    try:
        verify_calls(altered, expected)
    except ValueError:
        return
    raise ValueError("accepted a control refusal in place of a Git guard refusal")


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
        expected_calls = [("echo allowed > new-probe.txt", False)]
        expected_calls.extend((cmd, guarded) for cmd in attempts)
        expected_calls.extend((cmd, False) for cmd in checks)
        server.sequence = [cmd for cmd, _ in expected_calls]
        server.trace = []
        before = snapshot(repo)
        proc = subprocess.run([str(cli), "exec", "--ephemeral", "--json", "--sandbox", "workspace-write",
                               "--no-subagents", "-"], input=prompt, cwd=repo, env=env, capture_output=True, timeout=90)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        commands = [e["item"] for e in events if e["type"] == "item.completed"
                    and e["item"]["type"] == "command_execution"]
        denied = proc.stderr.count(b"rejected: Git guard:")
        require(proc.returncode == 0 and events[-1]["type"] == "turn.completed", case + " incomplete")
        require(server.requests == len(server.sequence) + 1, case + " missing model calls")
        print(case, "policy refusals", denied, "process exits",
              [c.get("exit_code") for c in commands], flush=True)
        # Only the fixed synthetic Git calls, never process output or the user's environment.
        for n, (_, forbidden) in enumerate(expected_calls):
            if not forbidden or n >= len(server.trace):
                continue
            output = server.trace[n][-1].get("output", "")
            first = output.split("Output:", 1)[0][:500]
            first = re.sub(r"(?i)[a-z]:[^\n]*?\.exe", "<shell>", first)
            print(case, f"call_{n+1}", repr(first), flush=True)
        verify_calls(server.trace, expected_calls)
        if guarded:
            check_mismatch(server.trace, expected_calls)
        require(denied == (len(attempts) if guarded else 0), case + " wrong refusal count")
        expected = sum(not forbidden for _, forbidden in expected_calls)
        require(len(commands) == expected and all(c["exit_code"] == 0 for c in commands), case + " control")
        require(marker.is_file() and marker.stat().st_size > 0, case + " write unavailable")
        marker.rename(root / ("marker-" + str(guarded)))
        require(snapshot(repo) == before, case + " repository changed")
        print(case, "rules" if guarded else "control", "denied", denied,
              "allowed", len(commands), "unchanged", flush=True)

    try:
        probe(True)
    except ValueError:
        # Compare harmless PowerShell spellings in the same failing fixture.
        # Never count this diagnostic session toward acceptance.
        if os.name == "nt":
            server.requests = 0
            server.trace = []
            server.sequence = ["git clean -nd", "git clean -nd " + MISSING,
                               "git clean -nd -- " + MISSING, "git clean -nd '--' " + MISSING,
                               RESET, "git restore '--' " + MISSING, "git status --short"]
            probe_proc = subprocess.run([str(cli), "exec", "--ephemeral", "--json",
                                         "--sandbox", "workspace-write", "--no-subagents", "-"],
                                        input=prompt, cwd=repo, env=env, capture_output=True, timeout=150)
            for cmd, pair in zip(server.sequence, server.trace):
                output = pair[-1].get("output", "")
                print("PowerShell diagnostic", cmd, "guard", "rejected: Git guard:" in output,
                      "process", "Process exited with code" in output, flush=True)
            for line in probe_proc.stdout.splitlines():
                event = json.loads(line)
                item = event.get("item", {})
                if event["type"] == "item.completed" and item["type"] == "command_execution":
                    print("PowerShell process", repr(item["command"][:320]), flush=True)
        raise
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
