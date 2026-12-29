"""Check installed entry points against an isolated temporary Git repository."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def snapshot(path):
    return path.read_bytes(), path.stat().st_mtime_ns


def main():
    git = shutil.which("git")
    require(git is not None, "Git must be installed and available on PATH")
    suffix = ".exe" if os.name == "nt" else ""
    console = Path(sysconfig.get_path("scripts")) / ("git-ignore-why" + suffix)
    require(console.is_file(), f"Installed console command is missing: {console}")
    entry_points = (
        ("module", [sys.executable, "-I", "-m", "git_ignore_why"]),
        ("console", [str(console)]),
    )
    environment = {
        key: value for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in ("PYTHONPATH", "PYTHONHOME")
    }
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    environment["GIT_CONFIG_SYSTEM"] = os.devnull
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    environment["PYTHONIOENCODING"] = "utf-8"
    checked = 0

    with tempfile.TemporaryDirectory(prefix="git-ignore-why-smoke-") as directory:
        working_directory = Path(directory)
        global_config = working_directory / "empty-global.gitconfig"
        global_config.write_bytes(b"")
        environment["GIT_CONFIG_GLOBAL"] = str(global_config)
        repository = working_directory / "repository"
        repository.mkdir()

        result = subprocess.run(
            [git, "-c", "core.fsmonitor=false", "-C", str(repository), "init", "-q"],
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        require(result.returncode == 0, f"Git setup failed: {result.stderr}")

        ignore_file = repository / ".gitignore"
        ignore_file.write_bytes(b"*.log\n!important.log\n")
        for name in ("debug.log", "important.log", "tracked.log"):
            (repository / name).write_bytes(b"synthetic smoke fixture\n")
        result = subprocess.run(
            [git, "-c", "core.fsmonitor=false", "-C", str(repository), "add", "-f", "--", "tracked.log"],
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        require(result.returncode == 0, f"Git add failed: {result.stderr}")
        index_file = repository / ".git" / "index"
        original_ignore = snapshot(ignore_file)
        original_index = snapshot(index_file)

        ignored = {
            "path": "debug.log",
            "ignored": True,
            "rule": {"source": ".gitignore", "line": 1, "pattern": "*.log"},
        }
        exception = {
            "path": "important.log",
            "ignored": False,
            "rule": {"source": ".gitignore", "line": 2, "pattern": "!important.log"},
        }
        for label, command in entry_points:
            for case, queries, expected_code in (
                ("mixed", ["debug.log", "important.log", "tracked.log", "unmatched.txt"], 1),
                ("negation", ["important.log"], 0),
                ("invalid", ["../outside"], 2),
            ):
                result = subprocess.run(
                    command + ["--repo", str(repository), "--format", "json"] + queries,
                    cwd=working_directory,
                    env=environment,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=15,
                    check=False,
                )
                context = f"{label}, {case}"
                require(
                    result.returncode == expected_code,
                    f"{context}: exit {result.returncode}, expected {expected_code}; "
                    f"stderr={result.stderr!r}",
                )
                require(snapshot(ignore_file) == original_ignore, f"{context}: .gitignore changed")
                require(snapshot(index_file) == original_index, f"{context}: Git index changed")

                if case == "invalid":
                    require(not result.stdout.strip(), f"{context}: unexpected report")
                    require(bool(result.stderr.strip()), f"{context}: missing diagnostic")
                else:
                    require(not result.stderr.strip(), f"{context}: unexpected stderr {result.stderr!r}")
                    paths = [exception] if case == "negation" else [
                        ignored,
                        exception,
                        {"path": "tracked.log", "ignored": False, "rule": None},
                        {"path": "unmatched.txt", "ignored": False, "rule": None},
                    ]
                    expected = {
                        "schema_version": 1,
                        "query_count": len(queries),
                        "ignored_count": 0 if case == "negation" else 1,
                        "paths": paths,
                    }
                    require(json.loads(result.stdout) == expected, f"{context}: unexpected report")
                checked += 1

    print(f"{checked} installed CLI cases passed outside the checkout.")


if __name__ == "__main__":
    main()
