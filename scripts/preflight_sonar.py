"""Run both Sonar gates for outgoing changes outside workflow definitions."""

import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from dotenv import dotenv_values


def _paths(*args: str) -> set[str]:
    output = subprocess.check_output(["git", *args, "-z"])
    return {os.fsdecode(path) for path in output.split(b"\0") if path}


def _needs_scan() -> bool:
    # Without a tracking branch we cannot rule out outgoing application commits.
    upstream = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "@{upstream}"],
        stdout=subprocess.DEVNULL,
    )
    if upstream.returncode:
        return True
    diff = ("diff", "--name-only", "--no-renames")
    paths = (
        _paths(*diff, "@{upstream}...HEAD")
        | _paths(*diff, "--cached")
        | _paths(*diff)
        | _paths("ls-files", "--others", "--exclude-standard")
    )
    return any(
        not path.endswith(".md")
        and not path.startswith("references/")
        and not (
            path.startswith("images/") and path.endswith((".png", ".jpg", ".jpeg"))
        )
        and not (
            path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml"))
        )
        for path in paths
    )


def _sonar_environment() -> dict[str, str]:
    local = dotenv_values(".env", interpolate=False)
    env = os.environ.copy()
    for key in (
        "SONAR_ORGANIZATION",
        "SONAR_PROJECT_KEY",
        "SONAR_PROJECT_NAME",
        "SONAR_HOST_URL",
        "SONAR_TOKEN",
    ):
        value = env.get(key, local.get(key))
        if not value or not value.strip():
            raise ValueError(f"Set {key} in the environment or .env (see .env.example)")
        env[key] = value
    env.pop("SONAR_PULL_REQUEST", None)
    env["SONAR_BRANCH"] = subprocess.check_output(
        ["git", "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    return env


def _scan() -> int:
    if not shutil.which("sonar-scanner"):
        raise ValueError("Install sonar-scanner (macOS: brew install sonar-scanner)")
    source = (ET.parse("coverage.xml").findtext("sources/source") or "").strip()
    if not source or Path(source).resolve() != Path.cwd():
        raise ValueError(
            "Regenerate coverage.xml with --cov=. from the repository root"
        )
    env = _sonar_environment()
    scan = subprocess.run(
        [
            "sonar-scanner",
            f"-Dsonar.organization={env['SONAR_ORGANIZATION']}",
            f"-Dsonar.projectKey={env['SONAR_PROJECT_KEY']}",
            f"-Dsonar.projectName={env['SONAR_PROJECT_NAME']}",
            f"-Dsonar.host.url={env['SONAR_HOST_URL']}",
            f"-Dsonar.branch.name={env['SONAR_BRANCH']}",
            "-Dsonar.qualitygate.wait=true",
            "-Dsonar.qualitygate.timeout=300",
        ],
        env=env,
    )
    if scan.returncode:
        return scan.returncode
    print("==> Require zero unresolved Sonar issues", flush=True)
    return subprocess.run(
        [sys.executable, "scripts/check_sonar_issues.py"], env=env
    ).returncode


def main() -> int:
    try:
        if not _needs_scan():
            print("No outgoing application changes requiring local Sonar analysis.")
            return 0
        return _scan()
    except (OSError, ValueError, ET.ParseError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: Sonar preflight failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
