"""Exercise Windows-specific paths and subprocess behavior on every host."""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from internal.symlinks import symlink_or_skip
from checks import cli_help
from checks._check_skill import invariant_checks as checks
from checks._check_skill.model import CheckResult
from runtime import unittest_worker


class WindowsCompatibilityTests(unittest.TestCase):
    def test_document_owners_references_and_diagnostics_use_catalog_paths(self):
        marker = checks.MARKER_TEMPLATE.format(id="EXAMPLE")
        owner = "references/core/owner.md"
        reference = "assets/package/work.template.md"
        registry = {"invariants": [{
            "id": "EXAMPLE", "owner": owner, "ownerPhrases": [],
            "referenceFiles": [reference], "contractFieldReason": "test",
        }]}
        for flavor in (PureWindowsPath, PurePosixPath):
            class PackagePath(flavor):
                def rglob(self, pattern):
                    return [self / "core/owner.md"]

            root = PackagePath("C:/skill" if flavor is PureWindowsPath else "/skill")
            assets = root / "assets"
            with self.subTest(flavor=flavor), patch.multiple(
                checks, ROOT=root, ASSETS=assets, REGISTRY_PATH=assets / "package/doc-invariants.json",
            ), patch.object(checks, "_load_registry", return_value=registry), patch.object(
                checks, "read_check_text", return_value=marker,
            ), patch.object(checks, "formalize", side_effect=lambda path: path):
                result = CheckResult()
                checks.check_doc_invariant_drift(result)
                self.assertEqual([], result.errors)
                detail = result.details["docInvariantDrift"]
                self.assertEqual(1, detail["contractChecks"])
                self.assertEqual("assets/package/doc-invariants.json", detail["registry"])
                self.assertEqual(owner, checks._contract_display_path(root / owner))

    def test_worker_does_not_probe_posix_processes_or_signals_on_windows(self):
        with patch.object(unittest_worker, "os", SimpleNamespace(name="nt")), patch.object(
            unittest_worker, "signal", SimpleNamespace(SIGTERM=15),
        ), patch.object(unittest_worker, "descendant_pids") as probe:
            unittest_worker.terminate_descendants(123)
            probe.assert_not_called()

    def test_only_missing_windows_symlink_privilege_is_skipped(self):
        for code, exception in ((1314, unittest.SkipTest), (5, PermissionError)):
            with self.subTest(code=code):
                error = PermissionError("access denied")
                error.winerror = code
                with patch.object(Path, "symlink_to", side_effect=error), self.assertRaises(exception):
                    symlink_or_skip(Path("link"), Path("target"))

    def test_help_retains_dependency_directories_without_package_bootstrap(self):
        deps = ROOT.parent / "Python dependencies"
        paths = os.pathsep.join(map(str, [ROOT / "tests", ROOT / "scripts", deps]))
        with patch.dict(os.environ, PYTHONPATH=paths), patch.object(
            cli_help, "declared_cli_paths", return_value=["scripts/wk.py"],
        ), patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "usage: wk")) as run:
            result = cli_help.validate_declared_help()
            self.assertEqual("PASSED", result["status"], result["errors"])
            self.assertTrue(run.called)
            for call in run.call_args_list:
                self.assertEqual(str(deps), call.kwargs["env"].get("PYTHONPATH"))
            self.assertEqual(paths, os.environ["PYTHONPATH"])
