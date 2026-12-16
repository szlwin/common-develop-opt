"""Read-only command hints must stay out of delivery and validation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from internal.symlinks import symlink_or_skip

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from runtime import project_environment


class ProjectDiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "订单 服务"
        self.root.mkdir()

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def cli(self, *flags, rc=0):
        run = subprocess.run([sys.executable, str(ROOT / "scripts/wk.py"), "env",
                              "--project-root", str(self.root), *flags], cwd=self.root,
                             env=dict(os.environ, PYTHONUTF8="1"), encoding="utf-8",
                             capture_output=True, timeout=30)
        self.assertEqual(rc, run.returncode, run.stderr + run.stdout[:500])
        return json.loads(run.stdout) if "--json" in flags else run.stdout

    def inspect(self):
        return project_environment.discover_commands(self.root)

    def test_opt_in_from_external_cwd_with_maven_reactor_and_vue(self):
        shutil.copytree(ROOT / "tests/fixtures/partial_refund", self.root, dirs_exist_ok=True)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        report = self.cli("--discover", "--json")
        self.assertEqual("DERIVED_NO_GATE", report["authority"])
        self.assertNotIn("capabilities", report)
        rows = {(r["cwd"], r["command"]): r for r in report["suggestions"]}
        for module in ("orders", "payments"):
            row = rows[module, "mvn test"]
            self.assertEqual(module + "/pom.xml", row["source"])
            self.assertEqual("pom.xml", row["moduleSource"])
        self.assertEqual("scripts.test:unit", rows["web", "pnpm run test:unit"]["selector"])
        self.assertEqual("web/package.json", rows["web", "pnpm run build"]["source"])
        self.assertEqual(["TypeScript", "Vue"], rows["web", "pnpm run build"]["frameworks"])
        self.assertIn("web/package.json", self.cli("--discover"))
        self.assertEqual({}, self.cli("--json")["capabilities"])
        self.assertNotIn("suggestions", self.cli("--check", "--json"))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_untrusted_scripts_are_never_executed_or_echoed(self):
        self.put("package.json", json.dumps({"scripts": {"test": "touch SECRET", "test:bad;ls": "oops"},
                                             "dependencies": {"react": "19"}}))
        self.put("package-lock.json", "{}")
        report = self.inspect()
        self.assertFalse((self.root / "SECRET").exists())
        self.assertNotIn("SECRET", str(report))
        self.assertEqual(["npm run test"], [x["command"] for x in report["suggestions"]])
        self.assertEqual(["React"], report["suggestions"][0]["frameworks"])
        self.put("yarn.lock", "")
        report = self.inspect()
        self.assertFalse(report["suggestions"])
        self.assertIn("yarn.lock", str(report["conflicts"]))
        self.assertIn("package-lock.json", str(report["conflicts"]))

    def test_gradle_includes_must_point_to_build_files(self):
        self.put("settings.gradle.kts", 'include(":orders", ":svc:pay", ":missing")')
        self.put("orders/build.gradle.kts", 'plugins { java }')
        self.put("svc/pay/build.gradle", "plugins { id 'java' }")
        report = self.inspect()
        self.assertEqual({"gradle :orders:test", "gradle :svc:pay:test"},
                         {x["command"] for x in report["suggestions"] if x["kind"] == "test"})
        self.assertTrue(all(x["cwd"] == "." for x in report["suggestions"]))
        self.assertIn("missing", str(report["unknowns"]))

    def test_go_python_and_dialect_evidence_do_not_imply_database_access(self):
        self.put("svc/go.mod", "module example.org/settlement\n")
        self.put("audit/pytest.ini", "[pytest]\ntestpaths = tests\n")
        self.put("db/a.sql", "CREATE TABLE payments (id BIGINT AUTO_INCREMENT PRIMARY KEY) ENGINE=InnoDB;")
        self.put("db/b.sql", "CREATE TABLE refunds (id BIGSERIAL PRIMARY KEY, body JSONB);")
        report = self.inspect()
        commands = {(s["cwd"], s["command"]) for s in report["suggestions"]}
        self.assertTrue({("svc", "go build ./..."), ("svc", "go test ./..."),
                         ("audit", "python -m pytest")} <= commands)
        self.assertNotIn("db", {c[0] for c in commands})
        self.assertEqual({("MySQL", "db/a.sql"), ("PostgreSQL", "db/b.sql")},
                         {(x["dialect"], x["source"]) for x in report["databases"]})
        self.assertIn("db/a.sql", str(report["unknowns"]))

    def test_environment_conflicts_keep_both_sources_and_do_not_grant_permission(self):
        self.put("web/package.json", '{"scripts":{"test":"vitest"}}')
        self.put("project_env.md", '```json common-develop-capabilities\n'
                 '{"test":{"command":"make check","cwd":"web"}}\n```')
        report = self.cli("--discover", "--json", rc=2)
        self.assertEqual("BLOCKED", report["status"])
        for value in ["make check", "project_env.md", "web/package.json", "npm run test"]:
            self.assertIn(value, str(report["conflicts"]))
        self.assertEqual("make check", self.cli("--json")["capabilities"]["test"]["command"])
        self.put("harness_env.md", '```json common-develop-capabilities\n{"test":{"available":false}}\n```')
        self.assertEqual("BLOCKED", self.inspect()["status"])
        self.assertIn("harness_env.md", str(self.inspect()["conflicts"]))

    def test_empty_invalid_dynamic_and_out_of_scope(self):
        self.assertEqual("UNKNOWN", self.inspect()["status"])
        self.put("node_modules/demo/go.mod", "module ignored")
        self.put("package.json", "broken")
        self.put("pom.xml", "<project><modules><module>../external</module></modules></project>")
        self.put("settings.gradle", 'include projectNames')
        self.put("misc/go.mod", "")
        report = self.inspect()
        self.assertFalse(report["suggestions"])
        self.assertEqual("UNKNOWN", report["status"])
        for name in ["package.json", "pom.xml", "settings.gradle", "misc/go.mod"]:
            self.assertIn(name, str(report["unknowns"]))

    def test_skip_linked_directories(self):
        outside = self.root.parent / "external"
        outside.mkdir()
        (outside / "go.mod").write_text("module secret")
        symlink_or_skip(self.root / "external", outside, target_is_directory=True)
        self.assertFalse(self.inspect()["suggestions"])

    def test_exact_choice_does_not_conflict_with_alternative_scripts(self):
        self.put("web/package.json", '{"packageManager":"pnpm@10.0.0","scripts":{"test":"vitest","test:unit":"vitest run"}}')
        self.put("project_env.md", '```json common-develop-capabilities\n'
                 '{"test":{"command":"pnpm run test","cwd":"./web"}}\n```')
        report = self.inspect()
        self.assertEqual("PASSED", report["status"])
        self.assertEqual(2, len(report["suggestions"]))
        self.assertFalse(report["conflicts"])

    def test_malformed_cwd_cannot_hide_unavailable_capability(self):
        self.put("go.mod", "module example.org/payments")
        for cwd in (None, "", 0, "../outside", "/external", "C:\\external", "missing"):
            with self.subTest(cwd=cwd):
                block = json.dumps({"test": {"available": False, "cwd": cwd}})
                self.put("project_env.md", f"```json common-develop-capabilities\n{block}\n```")
                self.assertEqual("BLOCKED", self.inspect()["status"])

    def test_workspace_manager_conflict_without_scripts(self):
        self.put("package.json", '{"packageManager":"pnpm@10.0.0"}')
        self.put("yarn.lock", "")
        self.put("go.mod", "module example.org/payments")
        report = self.inspect()
        self.assertEqual("BLOCKED", report["status"])
        self.assertIn("yarn.lock", str(report["conflicts"]))

    def test_conditional_gradle_include_marks_incomplete_coverage(self):
        self.put("web/build.gradle.kts", "plugins { java }")
        self.put("go.mod", "module example.org/payments")
        for settings in ('if (enabled) include(":web")', 'if (false)\n  include(":web")',
                         'if (false) {\n  include(":web")\n}', 'plugins.withId("extra") {\n  include(":web")\n}'):
            with self.subTest(settings=settings):
                self.put("settings.gradle.kts", settings)
                report = self.inspect()
                self.assertEqual("PARTIAL", report["status"])
                self.assertIn("settings.gradle.kts", str(report["unknowns"]))
                self.assertFalse(any("gradle" in s["command"] for s in report["suggestions"]))
