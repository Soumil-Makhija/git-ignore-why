"""Bounded, read-only Git ignore provenance for explicit relative paths."""

import os
from pathlib import PureWindowsPath
import re
import shutil
import subprocess
import tempfile
import threading

MAX_PATHS = 1000
MAX_PATH_LENGTH = 4096
MAX_PATH_BYTES = 1_048_576
MAX_OUTPUT_BYTES = 8_388_608
GIT_TIMEOUT = 10
_SELECTORS = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX",
)


class IgnoreError(ValueError):
    """Invalid query, unavailable Git, or an incomplete Git explanation."""


def _validate_paths(paths: list[str]) -> bytes:
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PATHS:
        raise IgnoreError(f"provide from 1 to {MAX_PATHS} paths")
    encoded = []
    total = 0
    for path in paths:
        if not isinstance(path, str) or not 1 <= len(path) <= MAX_PATH_LENGTH:
            raise IgnoreError(f"each path must contain from 1 to {MAX_PATH_LENGTH} characters")
        if "\0" in path or "\\" in path or path.startswith("/") or PureWindowsPath(path).drive:
            raise IgnoreError("use relative paths with forward slashes, without drives or NULs")
        components = (path[:-1] if path.endswith("/") else path).split("/")
        if any(component in ("", ".", "..") for component in components):
            raise IgnoreError("paths cannot contain empty, dot, or parent components")
        try:
            item = path.encode("utf-8") + b"\0"
        except UnicodeEncodeError as error:
            raise IgnoreError("paths must be encodable as UTF-8") from error
        total += len(item)
        if total > MAX_PATH_BYTES:
            raise IgnoreError(f"path input exceeds {MAX_PATH_BYTES} bytes")
        encoded.append(item)
    return b"".join(encoded)


def _run_git(repo: str | os.PathLike, payload: bytes) -> tuple[int, bytes]:
    executable = shutil.which("git")
    if executable is None:
        raise IgnoreError("Git must be installed and available on PATH")
    environment = os.environ.copy()
    for key in _SELECTORS:
        environment.pop(key, None)
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    environment["GIT_TERMINAL_PROMPT"] = "0"
    timed_out = threading.Event()
    try:
        # A finite input file avoids pipe deadlocks while stdout is read in chunks.
        with tempfile.TemporaryFile() as incoming:
            incoming.write(payload)
            incoming.seek(0)
            command = [
                executable, "-c", "core.fsmonitor=false", "-C", os.fspath(repo),
                "check-ignore", "--verbose", "--non-matching", "--stdin", "-z",
            ]
            with subprocess.Popen(command, stdin=incoming, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=environment) as process:
                def stop() -> None:
                    timed_out.set()
                    try:
                        process.kill()
                    except OSError:
                        pass

                timer = threading.Timer(GIT_TIMEOUT, stop)
                timer.daemon = True
                timer.start()
                try:
                    output = bytearray()
                    while True:
                        chunk = process.stdout.read(65_536)
                        if not chunk:
                            break
                        if len(output) + len(chunk) > MAX_OUTPUT_BYTES:
                            process.kill()
                            raise IgnoreError(f"Git output exceeds {MAX_OUTPUT_BYTES} bytes")
                        output.extend(chunk)
                    return_code = process.wait()
                    if timed_out.is_set():
                        raise IgnoreError(f"Git exceeded the {GIT_TIMEOUT}-second timeout")
                finally:
                    timer.cancel()
                    if process.poll() is None:
                        process.kill()
        return return_code, bytes(output)
    except OSError as error:
        raise IgnoreError("cannot execute Git or read its output") from error


def explain_paths(repo: str | os.PathLike, paths: list[str]) -> dict:
    """Explain paths relative to the exact selected working-tree directory."""
    payload = _validate_paths(paths)
    return_code, output = _run_git(repo, payload)
    if return_code not in (0, 1):
        raise IgnoreError("Git rejected the repository or a path; use a working tree and avoid crossing symlinks or submodules")
    fields = output.split(b"\0")
    if not fields or fields[-1] != b"" or len(fields) != len(paths) * 4 + 1:
        raise IgnoreError("Git returned an unexpected explanation format")
    try:
        decoded = [field.decode("utf-8") for field in fields[:-1]]
    except UnicodeDecodeError as error:
        raise IgnoreError("Git paths and ignore rules must use UTF-8") from error
    results = []
    for index, expected in enumerate(paths):
        source, line, pattern, path = decoded[index * 4:index * 4 + 4]
        if path != expected:
            raise IgnoreError("Git returned paths in an unexpected order or spelling")
        if source == line == pattern == "":
            rule = None
            ignored = False
        else:
            if not source or not pattern or len(line) > 20 or not re.fullmatch(r"[1-9][0-9]*", line):
                raise IgnoreError("Git returned an invalid matching rule")
            rule = {"source": source, "line": int(line), "pattern": pattern}
            ignored = not pattern.startswith("!")
        results.append({"path": path, "ignored": ignored, "rule": rule})
    return {
        "schema_version": 1,
        "query_count": len(results),
        "ignored_count": sum(result["ignored"] for result in results),
        "paths": results,
    }
