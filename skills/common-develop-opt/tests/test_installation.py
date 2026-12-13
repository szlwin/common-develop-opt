"""Installation diagnostics must work before a project or dependencies exist."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from runtime._wk import installation


class InstallationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def cli(self, *args, skill=ROOT, flags=()):
        return subprocess.run([sys.executable, *flags, str(skill / "scripts/wk.py"), "doctor",
                               "--installation", "--json", *args], cwd=self.root,
                              env=dict(os.environ, PYTHONPATH="", PYTHONUTF8="1"),
                              capture_output=True, encoding="utf-8", timeout=60)

    def failure(self, result, name):
        self.assertEqual(1, result.returncode, result.stderr)
        report = json.loads(result.stdout)
        self.assertIn(sys.executable, report["recheckCommand"])
        check = next(item for item in report["checks"] if item["id"] == name)
        self.assertEqual("FAILED", check["status"])
        self.assertIn("影响", check["message"])
        return check["message"]

    def test_dependency_missing_without_site_packages(self):
        message = self.failure(self.cli(flags=["-S"]), "dependency")
        self.assertIn(sys.executable, message)
        self.assertIn("requirements.txt", message)
        self.assertEqual([], list(self.root.iterdir()))

    def test_drift_and_import_failure(self):
        skill = self.root / "副本"
        shutil.copytree(ROOT, skill, ignore=shutil.ignore_patterns("__pycache__", ".git"))
        (skill / "SKILL.md").write_text("changed", encoding="utf-8")
        self.assertIn("SKILL.md", self.failure(self.cli(skill=skill), "manifest"))
        (skill / "scripts/document_core/wk_handlers.py").write_text("raise ImportError('missing')", encoding="utf-8")
        result = self.cli(skill=skill)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(sys.executable, result.stderr)
        self.assertIn("requirements.txt", result.stderr)

    def test_conflicting_project_declarations_are_read_only(self):
        for source, available in (("project_env.md", True), ("harness_env.md", False)):
            block = json.dumps({"test": {"available": available}})
            fence = chr(96) * 3
            (self.root / source).write_text(f"{fence}json common-develop-capabilities\n{block}\n{fence}\n", encoding="utf-8")
        before = {f: f.read_bytes() for f in self.root.iterdir()}
        self.assertIn("harness_env.md", self.failure(self.cli(), "environment"))
        self.assertEqual(before, {f: f.read_bytes() for f in self.root.iterdir()})

    def test_permission_error_is_not_treated_as_missing_symlink_privilege(self):
        with patch.object(installation.tempfile, "TemporaryDirectory", side_effect=PermissionError("denied")):
            result = installation.inspect(self.root, "ProjectManagerAgent")
        for item in ("directory", "symlink"):
            check = next(c for c in result["checks"] if c["id"] == item)
            self.assertEqual("FAILED", check["status"])
            self.assertIn("denied", check["message"])

    def test_installation_never_applies_repairs(self):
        self.assertNotEqual(0, self.cli("--fix", "--apply").returncode)
        self.assertEqual([], list(self.root.iterdir()))
