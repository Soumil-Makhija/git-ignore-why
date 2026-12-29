"""Git-backed ignore provenance in isolated, synthetic working trees."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from git_ignore_why.core import (
    GIT_TIMEOUT, MAX_OUTPUT_BYTES, MAX_PATH_BYTES, MAX_PATH_LENGTH, MAX_PATHS,
    IgnoreError, explain_paths,
)


OVERRIDES = ["GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
             "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX"]


@unittest.skipUnless(shutil.which("git"), "Git is required")
class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        global_config = self.root / "global.gitconfig"
        global_config.write_bytes(b"")
        environment = os.environ.copy()
        for name in OVERRIDES:
            environment.pop(name, None)
        environment.update(GIT_CONFIG_GLOBAL=str(global_config), GIT_CONFIG_NOSYSTEM="1")
        self.environment_patch = patch.dict(os.environ, environment, clear=True)
        self.environment_patch.start()
        self.addCleanup(self.environment_patch.stop)
        self.git("init", "--quiet")
        (self.repo / "tracked.txt").write_bytes(b"tracked content\n")
        self.git("add", "-f", "--", "tracked.txt")
        (self.repo / ".gitignore").write_bytes(
            b"*.log\n!important.log\n\\!literal\nbuild/\ntracked.txt\n"
        )
        (self.repo / "nested").mkdir()
        (self.repo / "nested" / ".gitignore").write_bytes(b"private.txt\n")

    def git(self, *arguments):
        return subprocess.run(["git", "-C", str(self.repo), *arguments],
                              check=True, capture_output=True, timeout=10)

    def test_patterns_negation_escaped_bang_directory_and_tracked(self):
        paths = ["future.log", "important.log", "!literal", "build/", "tracked.txt", "visible.txt"]
        report = explain_paths(self.repo, paths)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["query_count"], 6)
        self.assertEqual(report["ignored_count"], 3)
        self.assertEqual([row["path"] for row in report["paths"]], paths)
        rows = report["paths"]
        self.assertEqual(rows[0]["rule"], {"source": ".gitignore", "line": 1, "pattern": "*.log"})
        self.assertTrue(rows[0]["ignored"])
        self.assertFalse(rows[1]["ignored"])
        self.assertEqual(rows[1]["rule"], {"source": ".gitignore", "line": 2, "pattern": "!important.log"})
        self.assertTrue(rows[2]["ignored"])
        self.assertEqual(rows[2]["rule"]["pattern"], "\\!literal")
        self.assertEqual(rows[3]["rule"]["pattern"], "build/")
        for row in rows[4:]:
            self.assertFalse(row["ignored"])
            self.assertIsNone(row["rule"])

    def test_nested_info_and_global_exclude_provenance(self):
        (self.repo / ".git" / "info" / "exclude").write_bytes(b"info.tmp\n")
        global_ignore = self.root / "global-ignore"
        global_ignore.write_bytes(b"global.tmp\n")
        self.git("config", "--local", "core.excludesFile", str(global_ignore))
        rows = explain_paths(self.repo, ["nested/private.txt", "info.tmp", "global.tmp"])["paths"]
        self.assertTrue(all(row["ignored"] for row in rows))
        self.assertEqual(rows[0]["rule"], {"source": "nested/.gitignore", "line": 1, "pattern": "private.txt"})
        self.assertTrue(rows[1]["rule"]["source"].replace("\\", "/").endswith(".git/info/exclude"))
        self.assertTrue(rows[2]["rule"]["source"].replace("\\", "/").endswith("global-ignore"))
        self.assertEqual([row["rule"]["line"] for row in rows], [1, 1, 1])

    def test_duplicates_and_input_order_are_preserved(self):
        paths = ["future.log", "visible.txt", "future.log"]
        report = explain_paths(self.repo, paths)
        self.assertEqual(report["query_count"], 3)
        self.assertEqual(report["ignored_count"], 2)
        self.assertEqual([row["path"] for row in report["paths"]], paths)
        self.assertEqual(report["paths"][0], report["paths"][2])

    def test_paths_are_relative_to_supplied_worktree_subdirectory(self):
        report = explain_paths(self.repo / "nested", ["private.txt", "future.log", "visible.txt"])
        self.assertEqual([row["path"] for row in report["paths"]], ["private.txt", "future.log", "visible.txt"])
        self.assertEqual([row["ignored"] for row in report["paths"]], [True, True, False])
        self.assertEqual(report["paths"][0]["rule"]["pattern"], "private.txt")
        root_report = explain_paths(self.repo, ["private.txt"])
        self.assertEqual(root_report["ignored_count"], 0)

    def test_utf8_spaces_and_newlines_remain_exact(self):
        paths = ["with space.log", "line\nbreak.log", "café.log", " leading.log"]
        report = explain_paths(self.repo, paths)
        self.assertEqual([row["path"] for row in report["paths"]], paths)
        self.assertEqual(report["ignored_count"], 4)

    def test_nonmatches_are_successful_reports(self):
        self.assertEqual(explain_paths(self.repo, ["unseen.txt"]), {
            "schema_version": 1, "query_count": 1, "ignored_count": 0,
            "paths": [{"path": "unseen.txt", "ignored": False, "rule": None}],
        })

    def test_invalid_path_shapes_and_components(self):
        cases = [[], None, "a", ("a",), [None], [1], [True]]
        cases += [[path] for path in ["", "/absolute", "a\\b", "C:foo", "C:/foo",
                  "./a", "a/./b", "../a", "a/../b", "a//b", "a\0b", "a/.",
                  "a/..", "//server", "\ud800"]]
        for paths in cases:
            with self.subTest(paths=paths):
                with self.assertRaises(IgnoreError):
                    explain_paths(self.repo, paths)

    def test_path_limits_count_utf8_and_nul_bytes(self):
        self.assertEqual((MAX_PATHS, MAX_PATH_LENGTH, MAX_PATH_BYTES), (1000, 4096, 1048576))
        with patch("git_ignore_why.core.MAX_PATHS", 2):
            self.assertEqual(explain_paths(self.repo, ["a", "b"])["query_count"], 2)
            with self.assertRaises(IgnoreError):
                explain_paths(self.repo, ["a", "b", "c"])
        with patch("git_ignore_why.core.MAX_PATH_LENGTH", 3):
            explain_paths(self.repo, ["abc"])
            with self.assertRaises(IgnoreError):
                explain_paths(self.repo, ["abcd"])
        with patch("git_ignore_why.core.MAX_PATH_BYTES", 3):
            explain_paths(self.repo, ["é"])
            with self.assertRaises(IgnoreError):
                explain_paths(self.repo, ["é", "a"])
            with self.assertRaises(IgnoreError):
                explain_paths(self.repo, ["abc"])

    def test_output_bound_returns_error_instead_of_partial_report(self):
        self.assertEqual((MAX_OUTPUT_BYTES, GIT_TIMEOUT), (8388608, 10))
        with patch("git_ignore_why.core.MAX_OUTPUT_BYTES", 4):
            with self.assertRaises(IgnoreError):
                explain_paths(self.repo, ["future.log", "visible.txt"])

    def test_nonrepo_missing_and_bare_inputs_are_errors(self):
        bare = self.root / "bare.git"
        subprocess.run(["git", "init", "--quiet", "--bare", str(bare)],
                       check=True, capture_output=True, timeout=10)
        for repo in [self.root, self.root / "missing", self.repo / "tracked.txt", bare]:
            with self.subTest(repo=repo):
                with self.assertRaises(IgnoreError):
                    explain_paths(repo, ["a"])

    def test_repo_selection_ignores_inherited_git_location_overrides(self):
        with patch.dict(os.environ, {name: str(self.root / "invalid") for name in OVERRIDES}):
            report = explain_paths(self.repo, ["future.log", "tracked.txt"])
        self.assertEqual([row["ignored"] for row in report["paths"]], [True, False])

    def test_queries_preserve_source_index_bytes_and_mtimes(self):
        before = {str(path.relative_to(self.repo)): (path.read_bytes(), path.stat().st_mtime_ns)
                  for path in self.repo.rglob("*") if path.is_file()}
        explain_paths(self.repo, ["future.log", "tracked.txt", "nested/private.txt", "build/"])
        after = {str(path.relative_to(self.repo)): (path.read_bytes(), path.stat().st_mtime_ns)
                 for path in self.repo.rglob("*") if path.is_file()}
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
