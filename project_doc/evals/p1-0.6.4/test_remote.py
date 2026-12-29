"""Check the existing Git boundary using temporary repositories and local paths only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skills/common-develop-opt/scripts"))
from document_core import git_checkpoint as checkpoint


class RemoteInspectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        clean.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                     GIT_CEILING_DIRECTORIES=str(self.root.resolve().parent))
        env = patch.dict(os.environ, clean, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def repo(self, name):
        path = self.root / name
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        return path

    def test_failure_then_empty_then_configured(self):
        failed = checkpoint.run_git(self.root, "remote", "-v", check=False)
        self.assertNotEqual(0, failed.returncode)
        repo = self.repo("first")
        empty = checkpoint.run_git(repo, "remote", "-v")
        self.assertEqual("", empty.stdout)
        with self.assertRaises(checkpoint.GitCheckpointError):
            checkpoint.configured_remote(repo, "demo")
        checkpoint.run_git(repo, "remote", "add", "origin", "../first.git")
        self.assertIn("../first.git", checkpoint.run_git(repo, "remote", "-v").stdout)
        self.assertEqual("origin", checkpoint.configured_remote(repo, "demo"))

    def test_repository_and_destination_changes(self):
        first, second = self.repo("first"), self.repo("second")
        for path in first, second:
            checkpoint.run_git(path, "remote", "add", "origin", "../" + path.name + ".git")
            self.assertEqual("../" + path.name + ".git", checkpoint.remote_url(path, "origin"))
        checkpoint.run_git(first, "remote", "set-url", "origin", "../updated.git")
        self.assertEqual("../updated.git", checkpoint.remote_url(first, "origin"))
        checkpoint.run_git(first, "remote", "add", "review", "../review.git")
        checkpoint.run_git(first, "config", "branch.demo.remote", "review")
        self.assertEqual("review", checkpoint.configured_remote(first, "demo"))
        self.assertEqual("origin", checkpoint.configured_remote(second, "demo"))

    def test_missing_checkpoint_or_push_permission_stops_before_git(self):
        task = self.root / "version/V_TEST/task/demo"
        with patch("long_task.runtime_state", return_value={"version": "V_TEST"}), \
             patch.object(checkpoint.work_mode, "load_mode") as mode, \
             patch.object(checkpoint, "run_git") as git:
            for gc, gp, reason in [(False, True, "requires wk -gc"), (True, False, "not enabled")]:
                mode.return_value = SimpleNamespace(git_checkpoint=gc, git_push=gp), None
                with self.assertRaisesRegex(checkpoint.GitCheckpointError, reason):
                    checkpoint.push_checkpoint(task, agent="ProjectManagerAgent")
            git.assert_not_called()


if __name__ == "__main__":
    unittest.main()
