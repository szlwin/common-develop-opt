"""No real user config, approvals, model requests or destructive Git commands."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from runtime._wk import protection as guard, setup_skill as setup


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "项目 with spaces"
        self.root.mkdir()
        self.target = self.root / ".agents/skills/common-develop-opt"
        self.config = self.root / ".codex/hooks.json"

    def install(self, **kw):
        return setup.install(self.root, **kw)

    def status(self, *, readonly=True, **fields):
        def query(cli, root):
            hooks = [dict(eventName=event[0].lower() + event[1:], source="project",
                          sourcePath=str(self.config), enabled=True, trustStatus="trusted",
                          handlerType="command", timeoutSec=10, **{"async": False},
                          command=groups[-1]["hooks"][0]["command"])
                     for event, groups in json.loads(self.config.read_bytes())["hooks"].items()
                     if event in guard.EVENTS]
            if hooks:
                hooks[0].update(fields)
            return hooks, readonly
        with patch.object(guard, "host", return_value="/usr/bin/codex"), patch.object(guard, "query", query):
            return guard.inspect(self.root)["status"]

    def test_managed_rules_are_reversible_and_project_only(self):
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        source = ROOT / "hooks/git-guard.rules"
        setup.install(self.home, globally=True)
        self.assertFalse((self.home / ".codex/rules").exists())
        self.assertFalse(rules.exists())
        token = self.install()
        self.assertEqual(source.read_bytes(), rules.read_bytes())
        self.assertIsNone(self.install())
        undo = self.install(rollback=token)
        self.assertFalse(rules.exists())
        self.install(rollback=undo)
        self.assertEqual(source.read_bytes(), rules.read_bytes())

    def test_rule_conflict_precedes_package_or_config_changes(self):
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        rules.parent.mkdir(parents=True)
        rules.write_bytes(b"# personal rules\n")
        with self.assertRaisesRegex(ValueError, "rules"):
            self.install()
        self.assertEqual(b"# personal rules\n", rules.read_bytes())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.config.with_name("config.toml").exists())
        self.assertFalse(self.target.exists())

    def test_preexisting_matching_rules_survive_rollback(self):
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        rules.parent.mkdir(parents=True)
        rules.write_bytes((ROOT / "hooks/git-guard.rules").read_bytes())
        other = rules.with_name("personal.rules")
        other.write_bytes(b"# keep")
        self.install(rollback=self.install())
        self.assertEqual((ROOT / "hooks/git-guard.rules").read_bytes(), rules.read_bytes())
        self.assertEqual(b"# keep", other.read_bytes())

    def test_rules_changed_or_removed_cannot_pass_or_be_overwritten(self):
        token = self.install()
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        rules.write_bytes(b"# edited")
        self.assertEqual("BROKEN", self.status())
        with self.assertRaises(ValueError):
            self.install(rollback=token)
        self.assertEqual(b"# edited", rules.read_bytes())
        rules.unlink()
        self.assertEqual("BROKEN", self.status())
        with self.assertRaises(ValueError):
            self.install(rollback=token)

    def test_rules_without_hooks_do_not_grant_launch(self):
        self.install()
        self.config.unlink()
        self.assertEqual("UNPROTECTED", self.status())
        with patch.object(subprocess, "call") as start:
            for write in (False, True):
                with self.assertRaises(ValueError):
                    guard.launch(self.root, write=write)
            start.assert_not_called()

    def test_concurrent_rules_edit_survives_install_failure(self):
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        original = setup.write_config
        def edit(*args, **kwargs):
            original(*args, **kwargs)
            rules.write_bytes(b"# edited")
        with patch.object(setup, "write_config", edit):
            with self.assertRaisesRegex(ValueError, "rules"):
                self.install()
        self.assertEqual(b"# edited", rules.read_bytes())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.config.with_name("config.toml").exists())
        self.assertFalse(self.target.exists())

    def test_stale_installation_cannot_claim_identical_user_rules(self):
        first = self.install()
        self.install(rollback=first)
        rules = self.root / guard.RULES_PATH
        rules.write_bytes(guard.RULES.read_bytes())
        second = self.install()
        with self.assertRaisesRegex(ValueError, "编号"):
            self.install(rollback=first)
        self.install(rollback=second)
        self.assertEqual(guard.RULES.read_bytes(), rules.read_bytes())

    def test_last_moment_edit_survives_rollback_and_failure_cleanup(self):
        rules = self.root / guard.RULES_PATH
        rename = Path.rename

        def edit(path, destination):
            if path == rules:
                path.write_bytes(b"# saved just before removal")
            return rename(path, destination)

        with patch.object(Path, "rename", edit), patch.object(setup, "write_config", side_effect=OSError):
            with self.assertRaisesRegex(ValueError, "rules"):
                self.install()
        self.assertEqual(b"# saved just before removal", rules.read_bytes())
        rules.unlink()
        token = self.install()
        with patch.object(Path, "rename", edit):
            with self.assertRaisesRegex(ValueError, "rules"):
                self.install(rollback=token)
        self.assertEqual(b"# saved just before removal", rules.read_bytes())
        self.assertTrue(self.config.exists())
        self.assertTrue(self.target.exists())

    def test_conflicting_save_preserves_both_files(self):
        token = self.install()
        policy = self.root / guard.POLICY_PATH
        rename = Path.rename
        moved = []

        def edit(path, destination):
            if path != policy:
                return rename(path, destination)
            path.write_bytes(b"first edit")
            moved.append(rename(path, destination))
            path.write_bytes(b"second edit")
            return moved[-1]

        with patch.object(Path, "rename", edit), self.assertRaisesRegex(ValueError, "恢复冲突"):
            self.install(rollback=token)
        self.assertEqual(b"first edit", moved[0].read_bytes())
        self.assertEqual(b"second edit", policy.read_bytes())
        self.assertTrue((self.root / guard.RULES_PATH).exists())

    def test_partial_write_never_publishes_truncated_rules(self):
        write = Path.write_bytes
        raw = guard.RULES.read_bytes()

        def partial(path, data):
            if data == raw:
                write(path, data[:8])
                raise OSError("interrupted")
            return write(path, data)

        with patch.object(Path, "write_bytes", partial), self.assertRaisesRegex(OSError, "interrupted"):
            self.install()
        self.assertFalse((self.root / guard.RULES_PATH).exists())
        self.assertFalse((self.root / guard.POLICY_PATH).exists())
        self.assertTrue(self.install())
        self.assertEqual(raw, (self.root / guard.RULES_PATH).read_bytes())

    def test_publication_does_not_replace_a_concurrent_save(self):
        rules = self.root / guard.RULES_PATH
        link = os.link

        def create(source, destination):
            if destination == rules:
                rules.write_bytes(b"new user file")
            link(source, destination)

        with patch.object(os, "link", create), self.assertRaises(FileExistsError):
            self.install()
        self.assertEqual(b"new user file", rules.read_bytes())
        self.assertFalse((self.root / guard.POLICY_PATH).exists())

    def test_unsupported_links_leave_existing_hooks_in_place(self):
        for name, data in setup.defaults().items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        raw = b'{"hooks":{"Stop":[]}}'
        self.config.write_bytes(raw)
        inode = self.config.stat().st_ino
        with patch.object(os, "link", side_effect=OSError), self.assertRaisesRegex(OSError, "硬链接"):
            self.install()
        self.assertEqual(raw, self.config.read_bytes())
        self.assertEqual(inode, self.config.stat().st_ino)
        self.assertFalse(self.target.exists())

    def test_publication_retries_transient_unlink_failure(self):
        rules = self.root / guard.RULES_PATH
        unlink = Path.unlink
        failed = []

        def interrupt(path, **kwargs):
            if not failed and rules.exists() and path.samefile(rules):
                failed.append(path)
                raise PermissionError("busy")
            return unlink(path, **kwargs)

        with patch.object(Path, "unlink", interrupt):
            token = self.install()
        self.assertEqual(1, len(failed))
        self.assertFalse(failed[0].exists())
        self.assertEqual(1, rules.stat().st_nlink)
        self.assertIsNone(self.install())
        self.install(rollback=token)
        self.assertFalse(rules.exists())

    def test_hook_cleanup_conflict_reports_staging_and_original_backup(self):
        self.config.parent.mkdir()
        original = b'{"hooks":{"Stop":[]}}'
        self.config.write_bytes(original)
        unlink = Path.unlink
        busy = []

        def interrupt(path, **kwargs):
            if self.config.exists() and path.samefile(self.config):
                busy.append(path)
                raise PermissionError("busy")
            return unlink(path, **kwargs)

        with patch.object(Path, "unlink", interrupt), self.assertRaises(ValueError) as caught:
            self.install()
        self.assertEqual(3, len(busy))
        self.assertIn(str(busy[0]), str(caught.exception))
        self.assertIn(str(self.config), str(caught.exception))
        saved = Path(str(caught.exception).split("保留的备份 ")[-1])
        self.assertEqual(original, saved.read_bytes())
        self.assertTrue(self.config.samefile(busy[0]))

    def test_undo_upgrade_then_initial_install_redoes_only_last_step(self):
        first = self.install()
        original = self.config.read_bytes()
        with patch.object(setup, "prepare_hooks", return_value=original + b"\n"):
            upgrade = self.install()
        redo_upgrade = self.install(rollback=upgrade)
        self.assertEqual(original, self.config.read_bytes())
        redo_first = self.install(rollback=first)
        self.assertFalse(self.config.exists())
        self.install(rollback=redo_first)
        with self.assertRaisesRegex(ValueError, "编号"):
            self.install(rollback=redo_upgrade)
        self.assertEqual(original, self.config.read_bytes())
        self.assertEqual("PROTECTED", self.status())

    def test_missing_rules_are_repaired_without_granting_host_trust(self):
        self.install()
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        rules.unlink()
        self.assertEqual("BROKEN", self.status())
        self.assertTrue(self.install())
        self.assertEqual("UNTRUSTED", self.status(trustStatus="untrusted"))
        self.assertEqual("PROTECTED", self.status())

    def test_hardlinked_rules_are_not_managed(self):
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        rules.parent.mkdir(parents=True)
        personal = self.home / "personal.rules"
        original = (ROOT / "hooks/git-guard.rules").read_bytes()
        personal.write_bytes(original)
        os.link(personal, rules)
        with self.assertRaisesRegex(ValueError, "rules"):
            self.install()
        self.assertEqual(original, personal.read_bytes())
        self.assertFalse(self.config.exists())

    def test_rule_file_alone_does_not_authorize_global_or_manual_install(self):
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        rules.parent.mkdir(parents=True)
        rules.write_bytes((ROOT / "hooks/git-guard.rules").read_bytes())
        self.assertEqual("UNPROTECTED", self.status())
        self.assertFalse(self.config.exists())

    def test_existing_rule_file_and_config_are_not_removed_on_upgrade_rollback(self):
        token = self.install()
        rules = self.config.parent / "rules/common-develop-opt-git.rules"
        raw = rules.read_bytes()
        self.assertEqual(1, len(list(rules.parent.glob("*.rules"))))
        previous = self.target / "CHANGELOG.md"
        previous.write_bytes(b"prior version")
        update = self.install()
        self.install(rollback=update)
        self.assertEqual(raw, rules.read_bytes())
        self.assertTrue(self.config.with_name("config.toml").is_file())
        self.assertEqual(b"prior version", previous.read_bytes())
        with self.assertRaises(ValueError):
            self.install(rollback=token)

    def test_host_must_confirm_effective_default(self):
        self.install()
        self.assertEqual("BROKEN", self.status(readonly=False))
        safe = dict(sandbox_mode="read-only", approval_policy="never")
        self.assertTrue(guard.read_only_default(safe))
        for value in (None, {}, dict(safe, sandbox_mode="workspace-write"),
                      dict(safe, approval_policy="on-request"), dict(safe, default_permissions="other")):
            self.assertFalse(guard.read_only_default(value))

    def test_custom_codex_home_never_receives_project_policy(self):
        with patch.dict(os.environ, CODEX_HOME=str(self.config.parent)):
            with self.assertRaisesRegex(ValueError, "CODEX_HOME"):
                self.install()
        self.assertFalse(self.config.parent.exists())

    def test_default_policy_is_project_only_and_reversible(self):
        policy = self.config.with_name("config.toml")
        token = self.install()
        original = policy.read_bytes()
        self.assertIn(b'sandbox_mode = "read-only"', original)
        self.assertIn(b'approval_policy = "never"', original)
        self.assertFalse((self.home / ".codex/config.toml").exists())
        self.assertIsNone(self.install())
        undo = self.install(rollback=token)
        self.assertFalse(policy.exists())
        self.install(rollback=undo)
        self.assertEqual(original, policy.read_bytes())

    def test_conflicting_policy_refuses_before_install(self):
        self.config.parent.mkdir()
        policy = self.config.with_name("config.toml")
        for raw in (b'sandbox_mode="workspace-write"', b'# sandbox_mode = "read-only"', b''):
            policy.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "config.toml"):
                self.install()
            self.assertEqual(raw, policy.read_bytes())
            self.assertFalse(self.target.exists())
            self.assertFalse(self.config.exists())

    def test_preexisting_policy_is_preserved_on_rollback(self):
        self.config.parent.mkdir()
        policy = self.config.with_name("config.toml")
        raw = b'sandbox_mode = "read-only"\napproval_policy = "never"\nmodel = "local"\n'
        policy.write_bytes(raw)
        self.install(rollback=self.install())
        self.assertEqual(raw, policy.read_bytes())

    def test_policy_drift_invalidates_launch_and_rollback(self):
        token = self.install()
        policy = self.config.with_name("config.toml")
        raw = b'sandbox_mode = "workspace-write"\n'
        policy.write_bytes(raw)
        self.assertEqual("BROKEN", self.status())
        with self.assertRaises(ValueError):
            self.install(rollback=token)
        self.assertEqual(raw, policy.read_bytes())
        policy.unlink()
        self.assertNotEqual("PROTECTED", self.status())

    def test_manual_copy_can_enable_and_undo_protection_in_place(self):
        import shutil
        shutil.copytree(ROOT, self.target)
        entry = self.target / "SKILL.md"
        inode = entry.stat().st_ino
        with patch.object(setup, "ROOT", self.target):
            token = self.install()
            self.assertEqual("PROTECTED", self.status())
            self.assertIsNone(self.install())
            self.install(rollback=token)
        self.assertEqual(inode, entry.stat().st_ino)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.config.with_name("config.toml").exists())

    def test_policy_edit_during_hook_write_is_preserved(self):
        policy = self.config.with_name("config.toml")
        original = setup.write_config

        def edit(*args, **kwargs):
            original(*args, **kwargs)
            policy.write_bytes(b"keep")

        with patch.object(setup, "write_config", edit):
            with self.assertRaisesRegex(ValueError, "config.toml"):
                self.install()
        self.assertEqual(b"keep", policy.read_bytes())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.target.exists())

    def test_policy_creation_does_not_overwrite_concurrent_file(self):
        policy = self.config.with_name("config.toml")
        original = setup.prepare_hooks

        def edit(*args):
            result = original(*args)
            policy.write_bytes(b"keep")
            return result

        with patch.object(setup, "prepare_hooks", edit):
            with self.assertRaises(ValueError):
                self.install()
        self.assertEqual(b"keep", policy.read_bytes())
        self.assertFalse(self.target.exists())
        self.assertFalse(self.config.exists())

    def test_doctor_without_configuration_has_no_side_effects(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/wk.py"), "doctor",
                                 "--protection", "--json"], cwd=self.root, capture_output=True)
        self.assertNotEqual(0, result.returncode)
        self.assertEqual("UNPROTECTED", json.loads(result.stdout)["status"])
        self.assertEqual([], list(self.root.iterdir()))

    def test_global_install_does_not_register_hooks_or_touch_projects(self):
        setup.install(self.home, globally=True)
        self.assertTrue((self.home / ".codex/skills/common-develop-opt/SKILL.md").is_file())
        self.assertFalse((self.home / ".codex/hooks.json").exists())
        self.assertFalse(self.config.exists())

    def test_preserves_custom_hooks_and_rollback_restores_exact_bytes(self):
        other = {"hooks": [{"command": "echo other", "type": "command"}]}
        old = json.dumps({"hooks": {"PreToolUse": [other], "Stop": [other]}}).encode()
        self.config.parent.mkdir()
        self.config.write_bytes(old)
        self.target.mkdir(parents=True)
        (self.target / "SKILL.md").write_bytes(b"previous")
        backup = self.install()
        data = json.loads(self.config.read_bytes())["hooks"]
        self.assertEqual([other], data["Stop"])
        self.assertEqual(other, data["PreToolUse"][0])
        self.assertEqual(2, len(data["PreToolUse"]))
        self.assertEqual("PROTECTED", self.status())
        self.assertIsNone(self.install())
        self.install(rollback=backup)
        self.assertEqual(old, self.config.read_bytes())
        self.assertEqual(b"previous", (self.target / "SKILL.md").read_bytes())

    def test_active_host_and_exact_commands_required(self):
        self.install()
        self.assertEqual("PROTECTED", self.status())
        self.assertEqual("UNTRUSTED", self.status(trustStatus="modified"))
        for change in ({"enabled": False}, {"command": "echo fake"}, {"matcher": "Bash"},
                       {"source": "user"}, {"async": True}):
            self.assertNotEqual("PROTECTED", self.status(**change))
        with patch.object(guard, "host", side_effect=ValueError("unsupported")):
            self.assertEqual("BROKEN", guard.inspect(self.root)["status"])
        self.config.write_bytes(self.config.read_bytes().replace(b'"block"', b'"allow"'))
        self.assertEqual("BROKEN", self.status())

    def test_tampering_blocks_launch_and_rollback_after_new_edits(self):
        backup = self.install()
        snapshot, = self.config.parent.glob("git-guard/*/hooks/git_guard.py")
        snapshot.chmod(0o600)
        snapshot.write_bytes(b"changed")
        self.assertEqual("BROKEN", self.status())
        (self.target / "notes").write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.install(rollback=backup)
        self.assertEqual(b"keep", (self.target / "notes").read_bytes())

    def test_invalid_json_and_unsafe_backup_name_do_not_overwrite(self):
        self.config.parent.mkdir()
        self.config.write_bytes(b'{"hooks": {}, "hooks": {}}')
        with self.assertRaises(ValueError):
            self.install()
        with self.assertRaises(ValueError):
            self.install(rollback="../x")
        self.assertFalse(self.target.exists())
        self.assertEqual(b'{"hooks": {}, "hooks": {}}', self.config.read_bytes())

    def test_config_failure_restores_previous_package(self):
        self.target.mkdir(parents=True)
        (self.target / "SKILL.md").write_bytes(b"old")
        with patch.object(setup, "write_config", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.install()
        self.assertEqual(b"old", (self.target / "SKILL.md").read_bytes())
        self.assertFalse(self.config.with_name("config.toml").exists())
        self.assertFalse(self.config.exists())

    def test_rollback_first_install_preserves_unrelated_state_and_can_be_undone(self):
        token = self.install()
        undo = self.install(rollback=token)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.config.exists())
        self.install(rollback=undo)
        self.assertEqual("PROTECTED", self.status())

    def test_backup_mismatch_and_later_hook_edits_are_rejected(self):
        self.config.parent.mkdir()
        self.config.write_bytes(b'{"hooks":{}}')
        token = self.install()
        original = self.config.read_bytes()
        self.config.write_bytes(original + b" ")
        with self.assertRaises(ValueError):
            self.install(rollback=token)
        self.assertEqual(original + b" ", self.config.read_bytes())
        self.config.write_bytes(original)
        saved = self.config.parent / "git-guard/project-backups" / token / "hooks.previous"
        saved.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.install(rollback=token)
        self.assertEqual(original, self.config.read_bytes())

    def test_edited_project_skill_cannot_pass_using_clean_source(self):
        self.install()
        (self.target / "SKILL.md").write_bytes(b"changed")
        self.assertEqual("BROKEN", self.status())

    def test_redirected_paths_are_rejected_before_writing(self):
        try:
            self.config.parent.symlink_to(self.home, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            # Standard Windows users can still check the reparse-point branch.
            with patch.object(Path, "lstat") as probe:
                probe.return_value.st_mode = 0
                probe.return_value.st_file_attributes = 1024
                with self.assertRaises(ValueError):
                    guard.local(self.root, ".codex")
            return
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse((self.home / "git-guard").exists())

    def test_git_exclusions_preserve_existing_entries(self):
        rules = self.root / ".git/info/exclude"
        rules.parent.mkdir(parents=True)
        rules.write_bytes(b"keep")
        self.install()
        self.install()
        self.assertTrue(rules.read_bytes().startswith(b"keep\n"))
        self.assertEqual(1, rules.read_bytes().count(b"/.codex/hooks.json"))
        self.assertEqual(1, rules.read_bytes().count(b"/.codex/config.toml"))
        self.assertEqual(1, rules.read_bytes().count(b"/.codex/rules/common-develop-opt-git.rules"))

    def test_incomplete_and_duplicate_entries_fail_closed(self):
        self.install()
        current = json.loads(self.config.read_bytes())
        groups = current["hooks"]["PreToolUse"]
        groups *= 2
        self.config.write_text(json.dumps(current), encoding="utf-8")
        self.assertEqual("BROKEN", self.status())
        groups.clear()
        self.config.write_text(json.dumps(current), encoding="utf-8")
        self.assertEqual("BROKEN", self.status())

    def test_unverified_host_and_forwarded_flags_cannot_start_codex(self):
        with patch.object(guard.shutil, "which", return_value=sys.executable), patch.object(
                subprocess, "check_output", return_value=b"codex-cli unknown"):
            with self.assertRaises(ValueError):
                guard.host(self.root)
        for args in (["--write"], ["--launch", "--sandbox", "danger-full-access"],
                     ["--launch", "--dangerously-bypass-hook-trust"]):
            result = subprocess.run([sys.executable, str(ROOT / "scripts/install.py"),
                                     "--project", str(self.root), *args], capture_output=True)
            self.assertEqual(2, result.returncode)
        self.assertEqual([], list(self.root.iterdir()))

    def test_failed_config_write_preserves_concurrent_edit(self):
        self.config.parent.mkdir()
        self.config.write_bytes(b'{"hooks":{}}')
        concurrent = b'{"hooks":{"Stop":[]}}'

        original = setup.write_config

        def fail(path, raw, **kwargs):
            if raw == b'{"hooks":{}}':
                return original(path, raw, **kwargs)
            path.write_bytes(concurrent)
            raise PermissionError("concurrent edit")

        with patch.object(setup, "write_config", side_effect=fail):
            with self.assertRaises(PermissionError):
                self.install()
        self.assertEqual(concurrent, self.config.read_bytes())
        self.assertFalse(self.target.exists())

    def test_missing_installation_cannot_use_residual_trust(self):
        self.install()
        self.target.rename(self.home / "previous")
        self.assertEqual("UNPROTECTED", self.status())
        with patch.object(subprocess, "call") as start:
            for write in (False, True):
                with self.assertRaises(ValueError):
                    guard.launch(self.root, write=write)
            start.assert_not_called()

    def test_rollback_protects_user_backup_files(self):
        token = self.install()
        draft = self.target / "draft.bak"
        draft.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.install(rollback=token)
        self.assertEqual(b"keep", draft.read_bytes())

    def test_detects_package_changes_during_host_query(self):
        self.install()
        original = guard.definitions

        def query(cli, root):
            expected = original(root)
            (self.target / "SKILL.md").write_bytes(b"changed")
            return [dict(eventName=e[0].lower() + e[1:], source="project",
                         sourcePath=str(self.config), enabled=True, trustStatus="trusted",
                         handlerType="command", timeoutSec=10, **{"async": False},
                         command=g[0]["hooks"][0]["command"]) for e, g in expected.items()], True

        with patch.object(guard, "host", return_value="codex"), patch.object(guard, "query", query):
            self.assertEqual("BROKEN", guard.inspect(self.root)["status"])

    def test_rollback_cannot_reactivate_missing_or_changed_snapshot(self):
        undo = self.install(rollback=self.install())
        snapshot, = self.config.parent.glob("git-guard/*/hooks/git_guard.py")
        snapshot.rename(self.home / "saved")
        with self.assertRaises((OSError, ValueError)):
            self.install(rollback=undo)
        self.assertFalse(self.config.exists())
        snapshot.write_bytes(b"edited")
        snapshot.chmod(0o400)
        with self.assertRaises(ValueError):
            self.install(rollback=undo)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.target.exists())

    def test_runtime_bytecode_does_not_disable_rollback(self):
        token = self.install()
        cache = self.target / "scripts/__pycache__"
        cache.mkdir(exist_ok=True)
        (cache / "wk.cpython-311.pyc").write_bytes(b"runtime")
        self.assertIsNone(self.install())
        self.install(rollback=token)
        self.assertFalse(self.target.exists())

    def test_version_mismatch_is_distinct_from_corruption(self):
        self.install()
        entries = guard.verify(self.target)
        old = self.target / "CHANGELOG.md"
        old.write_bytes(b"older version")
        manifest = self.target / "FILE_MANIFEST.sha256"
        manifest.write_bytes(manifest.read_bytes().replace(
            entries["./CHANGELOG.md"].encode(), guard.digest(old.read_bytes()).encode()))
        result = guard.inspect(self.root)
        self.assertEqual("BROKEN", result["status"])
        self.assertEqual("VERSION_MISMATCH", result.get("reason"))
        self.assertNotIn("cli", result)

    def test_launch_refuses_unverified_sessions_and_pins_policy(self):
        with patch.object(guard, "inspect") as probe, patch.object(subprocess, "call", return_value=0) as start:
            for status in ("BROKEN", "UNPROTECTED", "UNTRUSTED"):
                probe.return_value = {"status": status}
                with self.assertRaises(ValueError):
                    guard.launch(self.root, write=True)
            start.assert_not_called()
            probe.return_value = {"status": "PROTECTED", "cli": "/usr/bin/codex"}
            for write, policy in ((False, "read-only"), (True, "workspace-write")):
                self.assertEqual(0, guard.launch(self.root, write=write))
                argv = start.call_args.args[0]
                self.assertEqual(policy, argv[argv.index("--sandbox")+1])
                self.assertIn("never", argv)
                self.assertNotIn("--dangerously-bypass-hook-trust", argv)


if __name__ == "__main__":
    unittest.main()
