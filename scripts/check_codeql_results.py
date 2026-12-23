"""Require a successful local CodeQL analysis with no findings at any level."""

import json
import sys
from collections import Counter
from pathlib import Path

REPORT = Path(".agent-tmp/codeql-local/results.sarif")


def _findings(run: dict) -> list[str]:
    if run["tool"]["driver"]["name"] != "CodeQL":
        raise ValueError("Unexpected analysis tool")
    invocations = run["invocations"]
    if not isinstance(invocations, list) or not invocations:
        raise ValueError("Missing CodeQL invocation")
    if any(invocation["executionSuccessful"] is not True for invocation in invocations):
        raise ValueError("Incomplete CodeQL analysis")
    results = run["results"]
    if not isinstance(results, list):
        raise ValueError("Invalid CodeQL results")
    return [result["ruleId"] for result in results]


def main() -> int:
    try:
        runs = json.loads(REPORT.read_text(encoding="utf-8"))["runs"]
        if not isinstance(runs, list) or not runs:
            raise ValueError("No CodeQL runs")
        counts = Counter(rule for run in runs for rule in _findings(run))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: Cannot verify CodeQL results: {exc}", file=sys.stderr)
        return 2
    if counts:
        print(f"ERROR: {counts.total()} CodeQL finding(s) in {REPORT}", file=sys.stderr)
        for rule, count in counts.items():
            print(f"  {rule}: {count}", file=sys.stderr)
        return 1
    print("CodeQL check passed: 0 findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
