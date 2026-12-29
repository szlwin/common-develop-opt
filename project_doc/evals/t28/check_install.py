"""T28-F. Check the real installer and Codex trust query using disposable homes only."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "skills/common-develop-opt"
INSTALL = PACKAGE / "scripts/install.py"
PREVIOUS = "b55a020825b3a3e9ac6695f9263d0be72208ebe1"  # v0.6.3 package tree


def require(ok, message):
    if not ok:
        raise ValueError(message)


def isolated(root, cli):
    repo = root / "项目 test"
    home = root / "user"
    codex = home / ".codex"
    repo.mkdir()
    codex.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "TEMP", "TMP", "TMPDIR",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "USERNAME", "SYSTEMDRIVE"}}
    env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(codex), LANG="en_US.UTF-8",
               PATH=str(cli.parent) + os.pathsep + os.environ["PATH"],
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONUTF8="1")
    if os.name == "nt":
        for key in ("APPDATA", "LOCALAPPDATA"):
            (home / key).mkdir()
            env[key] = str(home / key)
    subprocess.run(["git", "init", "-q"], check=True, cwd=repo, env=env)
    return repo, codex, env


def files(path):
    return {f.relative_to(path): f.read_bytes() for f in path.rglob("*") if f.is_file()}


def exercise(root, cli):
    repo, home, env = isolated(root, cli)
    target = repo / ".agents/skills/common-develop-opt"
    config = repo / ".codex/hooks.json"
    wk = target / "scripts/wk.py"

    def run(label, args, rc, expected, script=INSTALL):
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(script), *args],
                              cwd=repo, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=90, encoding="utf-8", errors="replace")
        output = proc.stdout + proc.stderr
        if proc.returncode != rc or expected not in output:
            print(output[-750:])
            raise ValueError(label)
        print(label, "exit", proc.returncode, expected, flush=True)
        return output

    def token(output):
        return re.search(r"回滚编号 ([a-f0-9]{32})", output).group(1)

    global_id = token(run("global", ["--global"], 0, "回滚编号"))
    require((home / "skills/common-develop-opt/SKILL.md").exists() and
            not (home / "hooks.json").exists() and not config.exists(), "global scope")
    run("global-undo", ["--global", "--rollback", global_id], 0, "RESTORED")
    project = ["--project", "."]
    launch = project + ["--launch"]
    run("empty", launch, 1, "UNPROTECTED")
    initial = token(run("project", project, 2, "UNTRUSTED"))
    require(files(target) == {f: data for f, data in files(PACKAGE).items()
                              if "__pycache__" not in f.parts and f.name != ".DS_Store"}, "package mismatch")
    run("doctor", ["doctor", "--protection", "--json"], 1, "UNTRUSTED", wk)
    run("readonly-denied", launch, 1, "UNTRUSTED")
    run("write-denied", launch + ["--write"], 1, "UNTRUSTED")
    run("repeat", project, 2, "已是相同版本")
    raw = config.read_bytes()
    malformed = json.loads(raw)
    del malformed["hooks"]["PreToolUse"]
    config.write_text(json.dumps(malformed), encoding="utf-8")
    run("partial", launch + ["--write"], 1, "BROKEN")
    config.write_bytes(raw)
    run("recovered", ["doctor", "--protection"], 1, "UNTRUSTED", wk)
    run("undo-first", project + ["--rollback", initial], 0, "RESTORED")
    require(not config.exists() and not target.exists(), "rollback of fresh install")

    # Archiving the package subtree omits the repository's .gitattributes.
    # Preserve the release blobs even with core.autocrlf=true on Windows.
    archive = subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                                       "archive", "--format=zip", PREVIOUS], cwd=ROOT)
    with zipfile.ZipFile(io.BytesIO(archive)) as old:
        old.extractall(target)
    old_files = files(target)
    manifest = old_files[Path("FILE_MANIFEST.sha256")]
    require(hashlib.sha256(manifest).hexdigest() ==
            "5b2974ad24cde760eeac8aa1b8d70f4e76df1a46a3ac8d2e6129d4c79e216cfe", "v0.6.3 manifest")
    for row in manifest.decode().splitlines():
        checksum, name = row.split("  ", 1)
        require(hashlib.sha256(old_files[Path(name)]).hexdigest() == checksum, "v0.6.3 bytes " + name)
    previous_config = b'{"hooks":{"Stop":[]}}'
    config.write_bytes(previous_config)
    upgrade = token(run("upgrade-v0.6.3", project, 2, "UNTRUSTED"))
    require(json.loads(config.read_bytes())["hooks"]["Stop"] == [], "custom group lost")
    undo = token(run("restore-v0.6.3", project + ["--rollback", upgrade], 0, "RESTORED"))
    require(files(target) == old_files and config.read_bytes() == previous_config, "restore mismatch")
    run("restore-candidate", project + ["--rollback", undo], 0, "RESTORED")
    run("recheck", ["doctor", "--protection", "--json"], 1, "UNTRUSTED", wk)
    require(not (home / "hooks.json").exists(), "global hooks changed")
    print("PASS T28-F 15/15", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, required=True)
    cli = parser.parse_args().codex.resolve(strict=True)
    with tempfile.TemporaryDirectory() as folder:
        exercise(Path(folder).resolve(), cli)
