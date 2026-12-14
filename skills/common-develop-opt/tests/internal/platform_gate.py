"""Run against an installed package from an empty project and save CI evidence."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import sysconfig
import venv


ROOT = Path(__file__).resolve().parents[2]
REPORTS = Path.cwd() / "reports"


def run(name, args, *, python=sys.executable, env=None):
    result = subprocess.run([python, *args], env=env, stdout=subprocess.PIPE, encoding="utf-8")
    (REPORTS / f"{name}.json").write_text(result.stdout, encoding="utf-8")
    if result.returncode:
        print(name, result.returncode, result.stdout[:1000])
    return result


def dependency_only():
    empty = Path.cwd().parent / "empty-venv"
    venv.create(empty, with_pip=False)
    python = empty / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = dict(os.environ, PYTHONPATH="")
    subprocess.check_call([python, "-c", "import importlib.util; assert not importlib.util.find_spec('jsonschema')"], env=env)
    env["PYTHONPATH"] = sysconfig.get_path("purelib")
    # Exercise the same environment filter used by every help subprocess.
    probe = (
        "import sys,subprocess; sys.path.insert(0,sys.argv[1]); "
        "from checks.cli_help import _help_environment; "
        "subprocess.check_call([sys.executable,'-c','import jsonschema'],env=_help_environment())"
    )
    subprocess.check_call([python, "-c", probe, ROOT / "scripts"], env=env)
    return run("pythonpath", [ROOT / "scripts/cli_help.py", "validate", "--json"], python=python, env=env)


def main():
    REPORTS.mkdir(exist_ok=True)
    # The implementation commit is available only in the source checkout.
    # Doctor and the full suite still verify the independently installed copy.
    source = Path(os.environ["GITHUB_WORKSPACE"]) / "skills/common-develop-opt"
    baseline = run("baseline", [ROOT / "scripts/baseline_guard.py", "status",
                                "--repo", source, "--require-clean", "--json"])
    doctor = run("installation", [ROOT / "scripts/wk.py", "doctor", "--installation", "--json"])
    gate = run("full", [ROOT / "scripts/quality_gate.py", "--profile", "full", "--json"])
    report = json.loads(gate.stdout)
    summary = report["summary"]
    units = [s for s in report["steps"] if s["category"] == "unit"]
    executed = sum(int(n) for s in units for n in re.findall(r"Ran (\d+) test", s["output"]))
    failures = [s["name"] for s in report["steps"] if s["status"] != "PASSED"]
    for step in report["steps"]:
        if step["name"] in failures:
            print(step["name"], step["output"][-4000:])
    handoff = [line for s in units for line in s["output"].splitlines() if "resumed=2" in line]
    entry = dict(commit=os.environ["GITHUB_SHA"], os=platform.platform(), python=platform.python_version(),
                 shell=os.environ["WK_SHELL"], executed=executed, failed=failures, handoff=handoff,
                 skipped=summary["skippedUnitTests"], timeouts=summary["timedOutSteps"], log="full.json")
    body = json.dumps(entry, ensure_ascii=False, indent=2)
    print(body, flush=True)
    (REPORTS / "summary.json").write_text(body, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
        print("    " + body.replace("\n", "\n    "), file=output)
    path_test = dependency_only()
    return int(any(r.returncode for r in (baseline, doctor, gate, path_test)) or
               bool(failures or entry["skipped"] or entry["timeouts"] or not executed or not handoff))


if __name__ == "__main__":
    raise SystemExit(main())
