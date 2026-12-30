# Install / Update Guide

`common-develop-opt` is the current installable Skill: one directory containing `SKILL.md`, `agents/`, `assets/`, `references/`, `scripts/`, `tests/`, `requirements.txt`, and the package support files. The repository root is a development and maintenance workspace; `skills/common-develop-opt/` is the installable bundle.

`skills/common-develop/` is the previous, pre-refactor package. It is kept for reference only; install it only when you explicitly need the legacy behavior.

## Install for Codex

### Project installation (recommended)

Run from a reviewed checkout or release copy, outside the destination. Use the same Python interpreter for installation, checks and launch. See [Python dependencies](#python-dependencies).

```bash
python3 -I -B skills/common-develop-opt/scripts/install.py --project "/path/to/project"
```

Already copied a reviewed package to `.agents/skills/common-develop-opt`? Run this from the project root instead. It configures protection in place without replacing the package.

```bash
python3 -I -B .agents/skills/common-develop-opt/scripts/install.py --project .
```

Project installation sets a read-only default and disables approval requests for all new Codex sessions that load this project's settings. This also affects sessions that do not invoke the Skill. Explicit sandbox options can override these defaults. An untrusted project may not load them.

The installer verifies the package, backs up the previous installation when replacing it, installs project Git deny rules, and merges two project hooks. Save the rollback ID. If the installer exits with code 2, the files are installed but host protection is still unverified. Review both project hooks individually in a new Codex session using `/hooks`. Then run these commands from the target project.

```bash
python3 -I -B .agents/skills/common-develop-opt/scripts/wk.py doctor --protection
python3 -I -B .agents/skills/common-develop-opt/scripts/install.py --project . --launch
```

The launcher verifies both hooks again before starting a read-only session. Add `--write` to the launch command to request workspace writes. Both modes stop if verification fails. Direct Codex launches and existing sessions do not go through this check.

### Global installation

```bash
python3 -I -B skills/common-develop-opt/scripts/install.py --global
```

Global installation and copying alone do not restrict project writes or register hooks. The installer preserves an existing alias to the same user's `.agents/skills/common-develop-opt`. Use project installation for each project you want to protect.

After installation, invoke the Skill as `$common-develop-opt`. Do not copy `skills/common-develop/` (the legacy package), repository README files, or repository Git metadata into the installed package.

## Python dependencies

Use Python 3.9 or newer. The package declares its runtime dependencies in `requirements.txt` (currently `jsonschema`). Prefer a dedicated virtual environment and install them before running package commands:

```sh
python3 -m venv /absolute/path/to/skill-venv
/absolute/path/to/skill-venv/bin/python -m pip install -r skills/common-develop-opt/requirements.txt
```

### Windows (PowerShell)

The following example installs the Skill for one project. Run it from a
reviewed release copy and set `$Project` to an existing project directory.

```powershell
$Project = 'C:\path to\project'
$Venv = Join-Path $HOME '.codex\skill-envs\common-develop-opt'
py -3 -m venv $Venv
$Python = Join-Path $Venv 'Scripts\python.exe'
$env:WK_SHELL = 'powershell'
$env:PYTHONUTF8 = '1'
& $Python -m pip install -r skills/common-develop-opt/requirements.txt
& $Python -I -B skills/common-develop-opt/scripts/install.py --project $Project
```

After reviewing the project hooks in Codex, check the installation and launch
the session from the same PowerShell terminal.

```powershell
$Skill = Join-Path $Project '.agents\skills\common-develop-opt'
& $Python -I -B "$Skill\scripts\wk.py" doctor --installation --project-root $Project
& $Python -I -B "$Skill\scripts\wk.py" doctor --protection --project-root $Project
& $Python -I -B "$Skill\scripts\install.py" --project $Project --launch
```

For global installation use `--global` instead of `--project` and its path.
Keep the virtual environment outside the package.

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
python3 -I -B .agents/skills/common-develop-opt/hooks/git_guard.py --preview
```

The installer creates `.codex/config.toml` only if absent. For an existing
file, the first two nonblank, noncomment lines must be the following two
settings in either order, formatted as shown. Keep any other settings below
them. Resolve conflicts manually before installing. Never duplicate keys.

```toml
sandbox_mode = "read-only"
approval_policy = "never"
```

The project installer places [Git deny rules](skills/common-develop-opt/hooks/git-guard.rules)
at `.codex/rules/common-develop-opt-git.rules`. If that file differs, installation
stops without replacing it. A Codex client loading these project rules can reject
matching Git prefixes even without trusted hooks. In Windows PowerShell,
a standalone `--` can prevent Git prefix matching, including for `git clean`.
Review and trust both project hooks, check for `PROTECTED`, and use the
checked launcher. Do not start an unprotected writable session. Use `git status --short` for inspection.
Rules do not prevent a prompt reaching the model or cover every flag order,
alias, wrapper, script or file tool. A file match does not confirm enforcement.

The project installer creates a read-only copy under `.codex/git-guard/` and
preserves unrelated handlers in `.codex/hooks.json`. Before trusting
`UserPromptSubmit` and `PreToolUse`, check the project source, interpreter,
script, state directory and arguments. Hooks can run outside the sandbox.
Never grant trust to an unreviewed checkout.

`wk doctor --protection` checks the manifest, script, configuration, state
directory, the host's live hook list and effective read-only defaults. It returns zero only for `PROTECTED`.
`UNPROTECTED` means the project package or its hook configuration is missing. For `UNTRUSTED`, check
project trust and review the hooks. For `BROKEN`, fix any reported integrity,
permission, interpreter or host errors. The checked launcher requires Codex
CLI 0.180.0-alpha.5.1. Other versions must be validated before enabling them.
It uses `--ask-for-approval never` and accepts no passthrough arguments.

Keep machine-specific hooks, permits and backups out of version control.
For a regular Git directory the installer adds three local hook exclusion rules. It also excludes the project configuration and rules file when it creates them.
Check previously tracked files and linked worktrees separately.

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

Run the installer from a new reviewed release copy with the same scope.
It stages and verifies the complete package before replacing the previous
directory. A failed replacement attempts to restore the earlier files.
Identical installations leave the current package in place.

To roll back, use the installation ID printed for the change. Run from an
external copy of the installer that issued the ID or a compatible newer
version, with the same project or global scope. Undo changes in reverse
order. Only the most recent rollback can be undone with its returned ID.
After multiple rollbacks, reinstall any additional versions you need.
An ID from a different installation cannot claim identical files.
The v0.6.4 installer does not understand project rules and can report
success while leaving a newer rule active. After rollback, check that
`.codex/rules/common-develop-opt-git.rules` matches its pre-install state.
Keep any pre-existing file. If ownership is unclear, inspect the backups
before changing the rule.

```bash
python3 -I -B skills/common-develop-opt/scripts/install.py --project "/path/to/project" --rollback ID
python3 -I -B skills/common-develop-opt/scripts/install.py --global --rollback ID
```

Rollback checks the package, hook configuration and project settings for
later edits. It removes only unchanged defaults and rules it created. Existing user settings remain in place. For an in-place
setup, the same installed script can undo that setup without moving itself. It restores
the previous package and project configuration, including their absence
before a first install. Local exclusion rules, script snapshots and backup
history remain in place. Project installation requires hard links within
the local configuration storage. If a concurrent save prevents recovery,
compare the current file with the backup path reported by the installer.
Keep the backups under `.codex/git-guard/` private.
A `RESTORED` result confirms file recovery only. Use the matching reviewed release to recheck the hooks. A different release cannot start the session.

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
