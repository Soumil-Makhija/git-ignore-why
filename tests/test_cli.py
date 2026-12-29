"""Installed-module CLI behavior with isolated Git configuration."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(shutil.which("git"), "Git is required")
class CliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        global_config = self.root / "global.gitconfig"
        global_config.write_bytes(b"")
        self.environment = os.environ.copy()
        for name in ["GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                     "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX"]:
            self.environment.pop(name, None)
        self.environment.update(GIT_CONFIG_GLOBAL=str(global_config), GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(["git", "init", "--quiet", str(self.repo)], env=self.environment,
                       check=True, capture_output=True, timeout=10)
        (self.repo / "tracked.txt").write_bytes(b"tracked\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "-f", "--", "tracked.txt"],
                       env=self.environment, check=True, capture_output=True, timeout=10)
        (self.repo / ".gitignore").write_bytes(b"*.log\n!important.log\ntracked.txt\n")

    def run_cli(self, *arguments, cwd=None):
        return subprocess.run(
            [sys.executable, "-m", "git_ignore_why", *map(str, arguments)],
            cwd=self.repo if cwd is None else cwd, env=self.environment,
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )

    def test_ignored_json_report_and_order(self):
        result = self.run_cli("future.log", "visible.txt", "future.log", "--repo", self.repo, "--format", "json")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(report["ignored_count"], 2)
        self.assertEqual([row["path"] for row in report["paths"]], ["future.log", "visible.txt", "future.log"])

    def test_default_repo_nonignored_tracked_and_negated(self):
        result = self.run_cli("tracked.txt", "important.log", "visible.txt", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(report["ignored_count"], 0)
        self.assertIsNone(report["paths"][0]["rule"])
        self.assertEqual(report["paths"][1]["rule"]["pattern"], "!important.log")

    def test_invalid_paths_and_repository_fail_without_partial_stdout(self):
        for arguments in [[], ["../outside"], ["future.log", "../outside"],
                          ["visible.txt", "--repo", str(self.root / "missing")]]:
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("error", result.stderr.lower())

    def test_text_escapes_newlines_in_path(self):
        result = self.run_cli("line\nbreak.log", "--format", "text")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn('"line\\nbreak.log"', result.stdout)
        self.assertNotIn("line\nbreak.log", result.stdout)

    def test_queries_leave_source_and_index_unchanged(self):
        watched = [self.repo / ".gitignore", self.repo / ".git" / "index", self.repo / "tracked.txt"]
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in watched]
        result = self.run_cli("future.log", "tracked.txt", "--format", "json")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual([(path.read_bytes(), path.stat().st_mtime_ns) for path in watched], before)


if __name__ == "__main__":
    unittest.main()
