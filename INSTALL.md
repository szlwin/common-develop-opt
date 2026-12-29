# Install / Update Guide

`common-develop-opt` is the current installable Skill: one directory containing `SKILL.md`, `agents/`, `assets/`, `references/`, `scripts/`, `tests/`, `requirements.txt`, and the package support files. The repository root is a development and maintenance workspace; `skills/common-develop-opt/` is the installable bundle.

`skills/common-develop/` is the previous, pre-refactor package. It is kept for reference only; install it only when you explicitly need the legacy behavior.

## Install for Codex

### Global

```bash
mkdir -p ~/.codex/skills
rm -rf ~/.codex/skills/common-develop-opt
cp -R skills/common-develop-opt ~/.codex/skills/common-develop-opt
```

### Project-level

```bash
mkdir -p .agents/skills
rm -rf .agents/skills/common-develop-opt
cp -R skills/common-develop-opt .agents/skills/common-develop-opt
```

After installation, invoke the Skill as `$common-develop-opt`. Do not copy `skills/common-develop/` (the legacy package), repository README files, or repository Git metadata into the installed package.

## Python dependencies

Use Python 3.9 or newer. The package declares its runtime dependencies in `requirements.txt` (currently `jsonschema`). Prefer a dedicated virtual environment and install them before running package commands:

```sh
python3 -m venv /absolute/path/to/skill-venv
/absolute/path/to/skill-venv/bin/python -m pip install -r skills/common-develop-opt/requirements.txt
```

### Windows (PowerShell)

For a global installation, place the complete `common-develop-opt` folder under
`$HOME\.codex\skills`. Move any previous copy outside the skills directory
before replacing it. Keep the virtual environment outside the package so its
files do not affect the manifest.

```powershell
$Skill = Join-Path $HOME '.codex\skills\common-develop-opt'
$Venv = Join-Path $HOME '.codex\skill-envs\common-develop-opt'
py -3 -m venv $Venv
$Python = Join-Path $Venv 'Scripts\python.exe'
& $Python -m pip install -r "$Skill\requirements.txt"
$env:WK_SHELL = 'powershell'
$env:PYTHONUTF8 = '1'
& $Python "$Skill\scripts\wk.py" doctor --installation
& $Python -X utf8 "$Skill\scripts\check_skill.py" -g ProjectManagerAgent --json
& $Python -X utf8 "$Skill\scripts\quality_gate.py" -g ProjectManagerAgent --profile full --json
```

If you already have a Python environment with the dependencies, set
`$Python` to that interpreter and run the checks directly. Windows task
validation commands use the system command shell (normally `cmd.exe`).
Write commands for that shell even when starting the Skill from PowerShell.

Check `summary.skippedUnitTests` in the full report. Windows error 1314 means
the account could not create a symbolic link. For complete coverage, rerun
the suite in an environment that permits symlinks, such as a Windows machine
with Developer Mode enabled. Normal Skill use does not require this permission.

## Optional Git protection in local Codex

For inspection only, run the following command from the project directory.
It reports tracked changes and untracked files. Exit 3 means local work was
found, 1 means inspection failed, and 0 means Git reported no changes.
It does not back up files or prevent subsequent writes.

```bash
python3 -I -B "$HOME/.codex/skills/common-develop-opt/hooks/git_guard.py" --preview
```

Installing the Skill alone does not register a hook. Check that your installed
version includes [git_guard.py](skills/common-develop-opt/hooks/git_guard.py).
Print the local configuration for a global install with one of these commands.
For a project install, substitute the path to your trusted copy.

```bash
python3 -I -B "$HOME/.codex/skills/common-develop-opt/hooks/git_guard.py" --print-config
```

```powershell
& $Python -I -B "$Skill\hooks\git_guard.py" --print-config
```

1. Run the configuration command from the target project root. It binds
   the state directory to this project. Use a reviewed, stable copy of the
   script. Hooks run outside the sandbox. Never trust an unreviewed checkout.
2. Add the generated `UserPromptSubmit` and `PreToolUse` entries to that
   project's `.codex/hooks.json`. Preserve unrelated hooks. Replace any
   earlier entries for this script, including the prompt hook. Keep local configuration,
   script copies and `.codex/git-guard-state/` out of version control.
3. Start a new Codex session in the trusted project. Open `/hooks`, verify
   the interpreter, script, arguments and project source for each entry,
   then trust each reviewed hook. Check that both are active. To undo,
   disable or remove just these two entries. Review again after updates.

The prompt hook rejects recognized cleanup requests before model dispatch,
even when the Skill was not named. For other prompts it creates a one-byte
permit named by a digest of the session and turn IDs. Every supported tool
needs a valid, writable permit. The tool hook denies recognized destructive
Git commands and agent-run previews, then revokes the permit for the rest
of the turn. Neither hook logs the prompt. Run previews directly in your
terminal. Each new turn requires its own permit.

End the session on hook or storage errors. If the host cannot persist a
revocation, only the current invocation is guaranteed to be denied. Check
both hooks again after recovery.

Use a host supporting both events and `onFailure: block`. This was verified
with Codex CLI 0.180.0-alpha.5.1. The hooks can miss unfamiliar phrasing,
scripts and already running commands. A disabled or untrusted hook offers
no protection. Keep sandboxing and backups in place.
See [Codex hooks](https://learn.chatgpt.com/docs/hooks) for trust and scope.

## Check setup from a project directory

Use the same interpreter that will run the task. You can run this before
creating `project_doc`. The default project root is the current directory.
For another existing directory, add `--project-root` followed by its path.

Bash (macOS or Linux)

```bash
/absolute/path/to/skill-venv/bin/python "$HOME/.codex/skills/common-develop-opt/scripts/wk.py" doctor --installation --json
```

Windows Command Prompt

```bat
set "WK_SHELL=cmd"
set "PYTHONUTF8=1"
"%USERPROFILE%\.codex\skill-envs\common-develop-opt\Scripts\python.exe" "%USERPROFILE%\.codex\skills\common-develop-opt\scripts\wk.py" doctor --installation --json
```

For PowerShell, use the setup above. Set `WK_SHELL` in each new session before
requesting commands. By default, Windows produces CMD commands and other
systems produce Bash commands. This setting only changes the commands you
copy from the CLI. The project keeps its declared validation commands.

Check `python` first if a dependency appears to be missing. The diagnostic
also checks package hashes, Git, UTF-8, directory access, symbolic links,
CLI startup and conflicting project declarations. It removes its temporary
files. It does not install packages, change permissions or apply repairs.
After fixing an issue, copy `recheckCommand` from the JSON report.

## Run from the repository

From the repository root, prefix executable paths with `skills/common-develop-opt/`:

```bash
python3 skills/common-develop-opt/scripts/wk.py help -g ProjectManagerAgent --json
python3 skills/common-develop-opt/scripts/check_skill.py -g ProjectManagerAgent --json
```

`--doc-root` points to the target project's document root, not to anything in this repository; see the note below.

## Run from an installed package

From the installed package directory, use the shorter paths:

```bash
cd ~/.codex/skills/common-develop-opt
python3 scripts/wk.py help -g ProjectManagerAgent --json
python3 scripts/ai_context.py resolve -g ProjectManagerAgent \
  --task-type implementation_plan --phase requirement_analysis \
  --prompt "describe the task" --doc-root /path/to/project_doc \
  --version V_1.0 --target TARGET_ID --json
```

`--doc-root` points to the project that owns the task facts. It must be a document root containing `version/`, not `version/V_1.0/` itself.

## Update

Replace the installed `common-develop-opt/` directory with the new `skills/common-develop-opt/` directory. The update is intentionally whole-directory so `SKILL.md`, contracts, scripts, references, and the manifest stay at the same revision. Do not overlay an older package: removed files would survive and invalidate the manifest.

```bash
rm -rf ~/.codex/skills/common-develop-opt
cp -R skills/common-develop-opt ~/.codex/skills/common-develop-opt
```

Restart or refresh the Agent environment after updating so Skill discovery reloads `SKILL.md` and `agents/openai.yaml`.

## Verify an installation

```bash
cd ~/.codex/skills/common-develop-opt
test -f SKILL.md
test -f agents/openai.yaml
python3 scripts/check_skill.py -g ProjectManagerAgent --json
python3 scripts/cli_help.py validate -g ProjectManagerAgent --json
```

The baseline guard is intended for the Git-backed source workspace. An installed copy without `.git` can run normal task commands and package checks, but it cannot provide a source-repository baseline comparison.
