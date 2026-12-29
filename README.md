# Git Ignore Why

Ask Git why particular paths are ignored, including the source file, line and
matching rule. This read-only CLI preserves your query order and reports tracked
files correctly. Requires Python 3.11 or newer and an installed `git` command;
there are no Python runtime dependencies.

## Install and try

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

This POSIX-shell demo creates a temporary repository with synthetic ignore rules:

```sh
demo_dir=$(mktemp -d)
git -C "$demo_dir" init -q
printf '%s\n' '*.log' '!important.log' > "$demo_dir/.gitignore"
.venv/bin/git-ignore-why --repo "$demo_dir" --format json debug.log important.log
```

The query exits **1** because `debug.log` is ignored by line 1 of `.gitignore`.
`important.log` is not ignored: line 2 matches and explicitly includes it. These
paths do not need to exist. A query for the exception alone exits **0**:

```sh
.venv/bin/git-ignore-why --repo "$demo_dir" important.log
```

Exit **1** means at least one queried path is ignored; **0** means none are.
Exit **2** means invalid arguments, an invalid repository or a Git execution,
timeout or output error. Stdout contains only the report.

On Windows, use `.venv\Scripts\python.exe` and
`.venv\Scripts\git-ignore-why.exe`; the demo above uses POSIX shell syntax.
After installation, `python -m git_ignore_why` accepts the same arguments.

## Reports and Git behavior

Use `--format json` for schema version 1:

```json
{
  "schema_version": 1,
  "query_count": 2,
  "ignored_count": 1,
  "paths": [
    {
      "path": "debug.log",
      "ignored": true,
      "rule": {"source": ".gitignore", "line": 1, "pattern": "*.log"}
    },
    {
      "path": "important.log",
      "ignored": false,
      "rule": {"source": ".gitignore", "line": 2, "pattern": "!important.log"}
    }
  ]
}
```

Omit `--format json` for text. Text reports JSON-quote paths and rules so spaces,
newlines and other control characters are unambiguous. A null `rule` means Git
reported no matching rule. Duplicate queries remain separate entries and count
separately.

The tool uses Git's verbose, non-matching, NUL-delimited `check-ignore` behavior.
An actual leading `!` in a matching rule means the path is not ignored; an
escaped `\!` is a literal pattern and can ignore a filename beginning with `!`.
Tracked files are not ignored here, even if their names match ignore patterns.
The tool does not use Git's `--no-index` mode.

Normal local and global ignore configuration is honored, including
`.git/info/exclude` and global excludes. Rule sources are returned as Git emits
them and may contain absolute paths from your machine. Review reports before
sharing them.

## Paths and limits

`--repo` defaults to the current directory. Paths are relative to the **exact
selected worktree directory**, which may be a subdirectory of a repository.
Bare repositories are invalid. There is no automatic recursive scan.

Provide 1 through 1,000 portable relative paths using forward slashes. Each path
may have at most 4,096 characters; the total UTF-8 input, including one NUL
separator per query, is limited to 1 MiB. Spaces, newlines and Unicode are
supported, as is a trailing slash for a directory query.

Absolute paths, Windows drive paths, backslashes, embedded NULs, `.` or `..`
components and empty internal components are rejected. Paths inside symlinks or
submodules may be rejected by Git. Paths and Git's rule output must be valid
UTF-8. Git output is limited to 8 MiB and each Git execution to 10 seconds.

The command changes no files, runs no hooks and makes no network requests. It
disables filesystem monitoring and optional Git locks, and strips inherited Git
path selectors before invoking Git. Ignore results describe Git's rules; they
do not inspect file contents or guarantee that a path is accessible.

## Development

```sh
python -m pip install .
python -m unittest discover -s tests -v
python scripts/smoke_install.py
python -m pip check
```

The smoke check initializes a temporary Git repository with isolated system and
global configuration, then tests both installed entry points from outside the
checkout. GitHub Actions checks installation and tests on Ubuntu and Windows
with Python 3.11 and 3.14.
