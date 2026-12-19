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

    def test_tool_requirements_are_not_compiler_targets_or_installed_versions(self):
        self.put("pom.xml", """<project xmlns="http://maven.apache.org/POM/4.0.0">
            <artifactId>service</artifactId><properties><maven.version>3.9.15</maven.version>
            <maven.compiler.release>8</maven.compiler.release></properties>
            <build><plugins><plugin><artifactId>maven-enforcer-plugin</artifactId>
            <executions><execution><goals><goal>enforce</goal></goals><configuration><rules>
            <requireMavenVersion><version>[${maven.version},)</version></requireMavenVersion>
            <requireJavaVersion><version>[17,)</version></requireJavaVersion>
            </rules></configuration></execution></executions></plugin></plugins></build></project>""")
        self.put("web/package.json", json.dumps({"engines": {"node": ">=20.19 || >=22.12"},
                 "packageManager": "pnpm@10.0.0", "scripts": {"build": "touch SECRET"}}))
        report = self.cli("--discover", "--json")
        self.assertEqual({("Maven", "[3.9.15,)", "pom.xml"), ("JDK", "[17,)", "pom.xml"),
                          ("Node.js", ">=20.19 || >=22.12", "web/package.json")},
                         {(r["tool"], r["version"], r["source"]) for r in report["toolRequirements"]})
        coverage = {r["source"]: r for r in report["commandCoverage"]}
        self.assertEqual("INFERRED", coverage["pom.xml"]["test"])
        self.assertEqual("DECLARED", coverage["web/package.json"]["build"])
        self.assertEqual("NOT_FOUND", coverage["web/package.json"]["test"])
        self.assertEqual("PARTIAL", report["status"])
        human = self.cli("--discover")
        for word in ("[3.9.15,)", "JDK", "Node.js", "未发现自动化测试"):
            self.assertIn(word, human)
        self.assertNotIn("SECRET", human)
        self.assertFalse((self.root / "web/SECRET").exists())

    def test_dynamic_versions_and_placeholder_tests_remain_unknown(self):
        self.put("pom.xml", """<project><artifactId>x</artifactId>
            <properties><java.version>8</java.version></properties>
            <build><plugins><plugin><artifactId>maven-enforcer-plugin</artifactId>
            <configuration><rules><requireJavaVersion><version>[${missing},)</version>
            </requireJavaVersion></rules></configuration></plugin></plugins></build></project>""")
        self.put("package.json", json.dumps({"engines": {"node": "$(echo SECRET)"},
                 "scripts": {"build": "vite build", "test": 'echo "Error: no test specified" && exit 1'}}))
        report = self.inspect()
        self.assertEqual([], report["toolRequirements"])
        self.assertNotIn("SECRET", str(report))
        self.assertNotIn("npm run test", str(report))
        self.assertIn("JDK", str(report["unknowns"]))
        self.assertIn("Node.js", str(report["unknowns"]))

    def reactor(self):
        modules = ("parser", "api", "client", "unrelated", "tests", "other")
        self.put("pom.xml", """<project><groupId>sample</groupId><artifactId>service</artifactId>
            <version>1</version><packaging>pom</packaging><properties><revision.local>1</revision.local></properties>
            <dependencyManagement><dependencies><dependency><groupId>sample</groupId>
            <artifactId>parser</artifactId><version>${revision.local}</version></dependency>
            </dependencies></dependencyManagement><modules>""" +
            "".join(f"<module>{name}</module>" for name in modules) + "</modules></project>")
        for name in modules:
            dep = {"api": "parser", "client": "api", "other": "parser", "tests": "parser",
                   "unrelated": "tests"}.get(name)
            group = "external" if name == "other" else "sample"
            version = "" if name == "api" else "<version>1</version>"
            scope = "<scope>test</scope>" if name == "tests" else ""
            self.put(f"{name}/pom.xml", f"""<project><parent><groupId>sample</groupId>
                <artifactId>service</artifactId><version>1</version></parent><artifactId>{name}</artifactId>
                <dependencies>""" + (f"""<dependency><groupId>{group}</groupId><artifactId>{dep}</artifactId>
                {version}{scope}</dependency>""" if dep else "") + "</dependencies></project>")

    def test_only_declared_reactor_consumers_are_suggested(self):
        self.reactor()
        report = self.cli("--discover", "--changed-module", "parser", "--json")
        paths = {row["module"]: row["path"] for row in report["moduleImpact"]["needsConfirmation"]}
        self.assertEqual({"api": ["parser", "api"], "client": ["parser", "api", "client"],
                          "tests": ["parser", "tests"]}, paths)
        self.assertEqual("DERIVED_NO_GATE", report["authority"])
        self.assertNotIn("impactEvidence", report)
        self.assertTrue(report["requiresConfirmation"])
        self.assertIn("parser → api → client", self.cli("--discover", "--changed-module", "parser"))
        self.assertNotIn("moduleImpact", self.inspect())

    def test_ambiguous_missing_or_incompatible_modules_do_not_grant_scope(self):
        self.reactor()
        bad = self.cli("--discover", "--changed-module", "../parser", "--json", rc=2)
        self.assertEqual("UNKNOWN", bad["status"])
        self.assertFalse(bad.get("moduleImpact"))
        self.put("other/pom.xml", "<project><groupId>sample</groupId><artifactId>parser</artifactId>"
                 "<version>1</version></project>")
        report = self.cli("--discover", "--changed-module", "parser", "--json")
        self.assertEqual("PARTIAL", report["status"])
        self.assertFalse(report["moduleImpact"]["needsConfirmation"])
        self.put("other/pom.xml", "<project><groupId>sample</groupId><artifactId>parser</artifactId>"
                 "<version>2</version></project>")
        report = self.cli("--discover", "--changed-module", "other", "--json")
        self.assertFalse(report["moduleImpact"]["needsConfirmation"])

    def test_business_scope_retains_excluded_technical_paths(self):
        self.reactor()
        self.put("sample/pom.xml", """<project><groupId>sample</groupId><artifactId>sample-app</artifactId>
            <version>1</version><dependencies><dependency><groupId>sample</groupId><artifactId>parser</artifactId>
            <version>1</version></dependency></dependencies></project>""")
        pom = self.root / "pom.xml"
        pom.write_text(pom.read_text(encoding="utf-8").replace("</modules>", "<module>sample</module></modules>"),
                       encoding="utf-8")
        args = ["--discover", "--changed-module", "parser"]
        before = self.cli(*args, "--json")
        self.assertIn("sample", {r["module"] for r in before["moduleImpact"]["needsConfirmation"]})
        report = self.cli(*args, "--exclude-module", "sample", "--exclude-module", "api", "--json")
        impact = report["moduleImpact"]
        self.assertEqual({"sample", "api"}, {r["module"] for r in impact["excluded"]})
        self.assertEqual({"client": ["parser", "api", "client"], "tests": ["parser", "tests"]},
                         {r["module"]: r["path"] for r in impact["needsConfirmation"]})
        self.assertEqual(before["suggestions"], report["suggestions"])
        for bad in ("parser", "typo", "../sample"):
            invalid = self.cli(*args, "--exclude-module", bad, "--json", rc=2)
            self.assertEqual("UNKNOWN", invalid["status"])
            self.assertNotIn("moduleImpact", invalid)

    def test_node_version_files_are_hints_and_do_not_create_commands(self):
        self.put(".nvmrc", "v20.12.1\n")
        self.put("web/.node-version", "22\n")
        report = self.inspect()
        self.assertEqual({"v20.12.1", "22"}, {r["version"] for r in report["toolRequirements"]})
        self.assertEqual("UNKNOWN", report["status"])
        self.assertFalse(report["suggestions"])

    def test_managed_test_scope_stops_at_direct_consumer(self):
        self.reactor()
        pom = self.root / "pom.xml"
        pom.write_text(pom.read_text(encoding="utf-8").replace("</dependency>", "<scope>test</scope></dependency>"),
                       encoding="utf-8")
        report = self.cli("--discover", "--changed-module", "parser", "--json")
        self.assertEqual({"api": "test", "tests": "test"},
                         {r["module"]: r["scope"] for r in report["moduleImpact"]["needsConfirmation"]})

    def test_inherited_dependency_from_sibling_parent(self):
        self.reactor()
        self.put("client/pom.xml", """<project><parent><groupId>sample</groupId>
            <artifactId>api</artifactId><version>1</version><relativePath>../api/pom.xml</relativePath>
            </parent><artifactId>client</artifactId></project>""")
        args = ["--discover", "--changed-module", "parser", "--json"]
        report = self.cli(*args)
        rows = {r["module"]: r for r in report["moduleImpact"]["needsConfirmation"]}
        self.assertEqual(["parser", "client"], rows["client"]["path"])
        self.assertEqual("api/pom.xml", rows["client"]["source"])
        self.put("client/pom.xml", """<project><parent><groupId>sample</groupId>
            <artifactId>api</artifactId><version>1</version><relativePath>../../other/pom.xml</relativePath>
            </parent><artifactId>client</artifactId></project>""")
        report = self.cli(*args)
        self.assertEqual("PARTIAL", report["status"])
        self.assertNotIn("client", {r["module"] for r in report["moduleImpact"]["needsConfirmation"]})

    def test_nontransitive_dependencies_end_at_first_consumer(self):
        self.reactor()
        pom = self.root / "api/pom.xml"
        original = pom.read_text(encoding="utf-8")
        for setting in ("<scope>provided</scope>", "<optional>true</optional>"):
            with self.subTest(setting=setting):
                pom.write_text(original.replace("</dependency>", setting + "</dependency>"), encoding="utf-8")
                report = self.cli("--discover", "--changed-module", "parser", "--json")
                self.assertEqual({"api", "tests"}, {r["module"] for r in report["moduleImpact"]["needsConfirmation"]})

    def test_enforcer_skip_property_is_respected(self):
        template = """<project><artifactId>app</artifactId><properties><disabled>VALUE</disabled></properties>
            <build><plugins><plugin><artifactId>maven-enforcer-plugin</artifactId>
            <configuration><skip>${disabled}</skip><rules><requireJavaVersion><version>[17,)</version>
            </requireJavaVersion></rules></configuration></plugin></plugins></build></project>"""
        for value, expected in (("true", 0), ("false", 1), ("${unresolved}", 0)):
            self.put("pom.xml", template.replace("VALUE", value))
            result = self.inspect()
            self.assertEqual(expected, len(result["toolRequirements"]))
            if value.startswith("$"):
                self.assertEqual("PARTIAL", result["status"])

    def test_windows_style_module_selectors(self):
        self.reactor()
        (self.root / "libs").mkdir()
        (self.root / "parser").rename(self.root / "libs/parser")
        pom = self.root / "pom.xml"
        name = "libs/Parser" if os.name == "nt" else "libs/parser"
        pom.write_text(pom.read_text(encoding="utf-8").replace(">parser</module>", f">{name}</module>"),
                       encoding="utf-8")
        report = self.cli("--discover", "--changed-module", r"libs\parser", "--exclude-module", "./api", "--json")
        self.assertEqual(["api"], [r["module"] for r in report["moduleImpact"]["excluded"]])
        self.assertIn("client", {r["module"] for r in report["moduleImpact"]["needsConfirmation"]})

    def test_test_jar_or_classifier_does_not_hide_main_jar(self):
        self.reactor()
        pom = self.root / "api/pom.xml"
        original = pom.read_text(encoding="utf-8")
        for detail in ("<type>test-jar</type>", "<classifier>tests</classifier>"):
            for first in (True, False):
                test_dep = ("<dependency><groupId>sample</groupId><artifactId>parser</artifactId>"
                            f"<version>1</version>{detail}<scope>test</scope></dependency>")
                text = (original.replace("<dependencies>", "<dependencies>" + test_dep) if first
                        else original.replace("</dependencies>", test_dep + "</dependencies>"))
                pom.write_text(text, encoding="utf-8")
                report = self.cli("--discover", "--changed-module", "parser", "--json")
                rows = {r["module"]: r for r in report["moduleImpact"]["needsConfirmation"]}
                self.assertEqual("compile", rows["api"]["scope"])
                self.assertEqual(["parser", "api", "client"], rows["client"]["path"])
