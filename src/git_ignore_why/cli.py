"""Readable and JSON Git ignore explanations."""

import argparse
import json
import sys

from . import __version__
from .core import IgnoreError, explain_paths


def render_text(report: dict) -> str:
    lines = []
    for result in report["paths"]:
        status = "ignored" if result["ignored"] else "not ignored"
        path = json.dumps(result["path"], ensure_ascii=True)
        rule = result["rule"]
        if rule is None:
            explanation = "no matching rule"
        else:
            source = json.dumps(rule["source"], ensure_ascii=True)
            pattern = json.dumps(rule["pattern"], ensure_ascii=True)
            explanation = f"{source}:{rule['line']} {pattern}"
        lines.append(f"{status} {path}: {explanation}")
    lines.append(f"{report['ignored_count']} of {report['query_count']} queried path(s) ignored.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explain explicit paths using Git's own ignore matcher.")
    parser.add_argument("paths", nargs="+", help="forward-slash paths relative to the selected working-tree directory")
    parser.add_argument("--repo", default=".", help="working-tree directory to run Git in (default: current directory)")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="report format (default: text)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    try:
        report = explain_paths(args.repo, args.paths)
    except IgnoreError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True) if args.format == "json" else render_text(report))
    return 1 if report["ignored_count"] else 0
