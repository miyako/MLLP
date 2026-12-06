"""Bump version tests: version selection, surface rewriting and dispatch guards."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / "scripts"))

from bump_version import apply, dispatch_source, next_version


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class NextVersionTests(unittest.TestCase):
    def test_increments_the_selected_mode(self):
        self.assertEqual(next_version("0.1.5", [], "patch"), "0.1.6")
        self.assertEqual(next_version("0.1.5", [], "minor"), "0.2.0")
        self.assertEqual(next_version("0.1.5", [], "major"), "1.0.0")

    def test_release_history_can_lead_the_source(self):
        self.assertEqual(next_version("0.1.5", ["v0.3.1", "v0.2.0"], "patch"), "0.3.2")
        self.assertEqual(next_version("0.1.5", ["v1.2.3"], "minor"), "1.3.0")

    def test_rejects_unknown_modes_and_prerelease_sources(self):
        with self.assertRaisesRegex(ValueError, "mode"):
            next_version("0.1.5", [], "nightly")
        with self.assertRaisesRegex(ValueError, "stable SemVer"):
            next_version("0.1.5-rc.1", [], "patch")


class ApplyTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix=".bump-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        write(self.root, "template.json", '{\n  "name": "MLLP",\n  "version": "0.1.5"\n}\n')
        write(self.root, "package.json", '{\n  "name": "MLLP",\n  "version": "0.1.5"\n}\n')
        write(self.root, "cli/main.go", 'package main\n\nconst version = "0.1.5"\n')

    def test_rewrites_every_surface(self):
        changed = apply(self.root, "0.2.0")
        self.assertEqual(changed, ["cli/main.go", "package.json", "template.json"])
        self.assertEqual(json.loads((self.root / "template.json").read_text())["version"], "0.2.0")
        self.assertEqual(json.loads((self.root / "package.json").read_text())["version"], "0.2.0")
        self.assertIn('const version = "0.2.0"', (self.root / "cli/main.go").read_text())

    def test_rejects_non_increasing_and_inconsistent_sources(self):
        with self.assertRaisesRegex(ValueError, "exceed"):
            apply(self.root, "0.1.5")
        write(self.root, "package.json", '{\n  "name": "MLLP",\n  "version": "0.1.4"\n}\n')
        with self.assertRaisesRegex(ValueError, "package.json"):
            apply(self.root, "0.1.6")
        write(self.root, "package.json", '{\n  "name": "MLLP",\n  "version": "0.1.5"\n}\n')
        write(self.root, "cli/main.go", 'package main\n\nconst version = "0.1.4"\n')
        with self.assertRaisesRegex(ValueError, "cli/main.go"):
            apply(self.root, "0.1.6")


class DispatchTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix=".bump-dispatch-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        environment = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        def git(*arguments):
            return subprocess.run(["git", *arguments], cwd=self.root, check=True,
                                  capture_output=True, text=True, env=environment).stdout.strip()
        git("init", "-q", "-b", "main")
        write(self.root, "template.json", "{}\n")
        git("add", "template.json")
        git("commit", "-q", "-m", "init")
        self.revision = git("rev-parse", "HEAD")
        self.git = git

    def test_selected_branch_dispatch_passes_guards(self):
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
               "GITHUB_SHA": self.revision}
        with patch("bump_version.ROOT", self.root):
            self.assertEqual(dispatch_source(env), ("refs/heads/main", self.revision))

    def test_rejects_non_dispatch_events_and_dirty_checkouts(self):
        with self.assertRaisesRegex(ValueError, "selected branch dispatch"):
            dispatch_source({"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main",
                             "GITHUB_SHA": self.revision})
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
               "GITHUB_SHA": self.revision}
        with patch("bump_version.ROOT", self.root):
            write(self.root, "scratch.txt", "dirty\n")
            with self.assertRaisesRegex(ValueError, "clean"):
                dispatch_source(env)


if __name__ == "__main__":
    unittest.main()
