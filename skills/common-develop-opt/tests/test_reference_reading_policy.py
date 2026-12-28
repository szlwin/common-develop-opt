"""Verify bounded Reference navigation through real routes and the reader."""
import copy
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from reference_policy import load_catalog, reading_plan, validate_reading_policy
from runtime import context_resolver, governance_profile
from document_core.reference_reader import read_resource, ReferenceReadError


class ReferenceReadingPolicyTests(unittest.TestCase):
    def test_parameter_lookup_examples_start_with_brief_help(self):
        guide = (ROOT / "references/recovery-archive/wk-cli.detail.md").read_text(encoding="utf-8")
        section = guide.split("## 命令发现", 1)[1].split("\n## ", 1)[0]
        examples = [shlex.split(line) for line in section.splitlines()
                    if line.startswith("python3 scripts/wk.py help ")]
        for script, command in (("wk", "start"), ("wk", "begin"), ("long_task", "advance-phase")):
            with self.subTest(command=command):
                suffix = ["--script", script, "--command", command]
                matches = [args for args in examples if "--script" in args
                           and args[args.index("--script"):][:4] == suffix]
                self.assertTrue(matches, f"Missing help for {command}")
                args = [sys.executable, "-B", *matches[0][1:]]
                self.assertNotIn("--json", args)
                brief = subprocess.check_output(args, cwd=ROOT, encoding="utf-8")
                full = json.loads(subprocess.check_output(args + ["--json"], cwd=ROOT, encoding="utf-8"))
                self.assertEqual(command, full["command"])
                self.assertIn("permissionQuery", full)
                self.assertIn("agentDefault", full)
                if command == "start":
                    for flag in ("--changed-scope", "--api-contract-impact", "--graph"):
                        self.assertIn(flag, brief)
                for arg in full["arguments"]:
                    for flag in arg["flags"]:
                        self.assertIn(flag, brief)

    def test_cross_module_examples_establish_scope_without_risk_hints(self):
        for page in ("SKILL.md", "references/getting-started.md"):
            with self.subTest(page=page):
                text = (ROOT / page).read_text(encoding="utf-8")
                examples = re.findall(r"`(--changed-scope [^`]+)`", text)
                self.assertTrue(examples)
                for example in examples:
                    args = shlex.split(example)
                    self.assertEqual(["--changed-scope"] * len(args[1::2]), args[::2])
                    facts = governance_profile.scope_facts(args[1::2], {}, {})
                    self.assertIn("cross-module", facts)

    def test_requirement_topics_link_directly_to_indexed_files(self):
        references = ROOT / "references"
        index = references / "requirement-design" / "README.md"

        def targets(page):
            links = re.findall(r"\]\(([^)]+\.md)\)", page.read_text(encoding="utf-8"))
            return {(page.parent / path).resolve() for path in links}

        topics = targets(references / "requirement-and-design.md")
        indexed = targets(index)
        self.assertIn(index.with_name("cross-module-impact.md").resolve(),
                      targets(references / "getting-started.md"))
        for name in ("requirement-analysis-core", "requirement-confirmation-core",
                     "requirement-acceptance", "requirement-traceability", "business-model",
                     "business-flow", "design-core", "cross-module-impact", "implementation-plan"):
            with self.subTest(name=name):
                path = index.with_name(name + ".md").resolve()
                self.assertIn(path, topics)
                self.assertIn(path, indexed)
                self.assertTrue(path.is_file())

    def test_first_remote_query_has_its_own_exit_code(self):
        entry = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        rule = next(line for line in entry.splitlines() if "**核对远端**" in line)
        for term in ("单独", "git remote -v", "退出码为 0", "输出为空", "复用", "推送前"):
            self.assertIn(term, rule)

    def test_remote_reuse_is_scoped_to_read_only_inspection(self):
        guide = (ROOT / "references/git-and-delivery.md").read_text(encoding="utf-8")
        section = guide.split("## 交付前检查", 1)[1].split("\n## ", 1)[0]
        for condition in ("git remote -v", "同一仓库", "只读", "退出码", "失败",
                          "切换", "配置变化", "推送前", "授权"):
            self.assertIn(condition, section)

    def test_every_task_route_has_one_primary_and_bounded_upgrades(self):
        routing = context_resolver.load_routing()
        for route in routing['routes']:
            for task_type in route['taskTypes']:
                with self.subTest(task=task_type):
                    routed = context_resolver.resolve_context(task_type)
                    plan = reading_plan(ROOT, routed)
                    self.assertTrue((ROOT / plan['primary']['path']).is_file())
                    self.assertLessEqual(len(plan['upgradeChain']), 3)
                    self.assertEqual(len(routed['resources']) - 1, len(plan['supportingResourceIds']))
                    for edge in plan['upgradeChain']:
                        self.assertTrue((ROOT / edge['target']).is_file())
                        self.assertEqual('CONDITION_NOT_REQUESTED', edge['omissionReason'])

    def test_ai_context_exposes_reading_plan(self):
        run = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/ai_context.py'),
                              'resolve', '--task-type', 'implementation_plan', '--json'],
                             capture_output=True, text=True, cwd=ROOT.parent)
        self.assertEqual(0, run.returncode, run.stderr)
        plan = json.loads(run.stdout)['referenceReadingPlan']
        self.assertTrue(plan['primary']['path'].endswith('/implementation-plan.md'))
        self.assertEqual(2, len(plan['upgradeChain']))

    def test_entry_does_not_expand_detail_parts(self):
        result = read_resource('implementation-plan', entry=True)
        self.assertNotIn('### TASK-01:', result['content'])
        self.assertLessEqual(result['contentBytes'], result['maxReadBytes'])
        alias = read_resource('implementation-plan-core')
        self.assertEqual(['implementation-plan-quick-rules'], alias['selectedSectionIds'])
        detail = read_resource('implementation-plan', query='Plan Review', max_sections=1)
        self.assertIn('Plan Review', detail['content'])

    def test_utf8_budget_rejects_incomplete_output(self):
        with self.assertRaisesRegex(ReferenceReadError, 'REFERENCE_READ_BUDGET_EXCEEDED'):
            read_resource('implementation-plan', entry=True, max_bytes=100)
        with self.assertRaisesRegex(ReferenceReadError, 'positive'):
            read_resource('implementation-plan', entry=True, max_bytes=-1)
        with self.assertRaisesRegex(ReferenceReadError, 'cannot be combined'):
            read_resource('implementation-plan', entry=True, full=True)

    def test_complete_catalog_is_valid(self):
        validate_reading_policy(ROOT, load_catalog(ROOT))

    def test_bad_metadata_and_missing_replacements_are_rejected(self):
        catalog = load_catalog(ROOT)
        mutations = [('maxReadBytes', 0, 'BUDGET_INVALID'),
                     ('deprecatedBy', 'references/missing.md', 'REPLACEMENT_MISSING'),
                     ('requires', ['references/missing.md'], 'DEPENDENCY_MISSING'),
                     ('nextOn', [{'when': 'ALWAYS', 'target': catalog['entries'][1]['target']}], 'UPGRADE_INVALID'),
                     ('role', 'anything', 'ROLE_INVALID')]
        for field, value, error in mutations:
            with self.subTest(field=field):
                invalid = copy.deepcopy(catalog)
                invalid['entries'][0][field] = value
                with self.assertRaisesRegex(ValueError, error):
                    validate_reading_policy(ROOT, invalid)

    def test_upgrade_cycles_and_unregistered_documents_are_rejected(self):
        catalog = load_catalog(ROOT)
        item = catalog['entries'][0]
        item['nextOn'] = [{'when': 'DETAIL_REQUIRED', 'target': item['target']}]
        with self.assertRaisesRegex(ValueError, 'REFERENCE_CYCLE'):
            validate_reading_policy(ROOT, catalog)
        catalog = load_catalog(ROOT)
        catalog['documents'].pop()
        with self.assertRaisesRegex(ValueError, 'COVERAGE_MISMATCH'):
            validate_reading_policy(ROOT, catalog)


if __name__ == '__main__':
    unittest.main()
