"""Exercise local Sonar selection and failure propagation without uploading a scan."""

import os
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from scripts import preflight_sonar as sonar


def _git(*args):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
    )


def test_outgoing_change_selection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _git("init", "-b", "main")
    workflow = Path(".github/workflows/test.yml")
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: original")
    Path("app.py").write_text("original")
    _git("add", ".")
    _git("commit", "-m", "base")
    assert sonar._needs_scan()
    _git("branch", "base")
    _git("branch", "--set-upstream-to=base")
    workflow.write_text("name: changed")
    Path("CHANGELOG.md").touch()
    _git("add", ".")
    _git("commit", "-m", "workflow only")
    Path("references").mkdir()
    Path("references/upstream.py").touch()
    assert sonar.main() == 0
    script = Path("new.py")
    script.touch()
    assert sonar._needs_scan()
    script.unlink()
    Path("app.py").write_text("changed")
    assert sonar._needs_scan()
    _git("add", "app.py")
    assert sonar._needs_scan()
    _git("commit", "-m", "application change")
    assert sonar._needs_scan()
    _git("branch", "-f", "base", "HEAD")
    assert not sonar._needs_scan()
    _git("mv", "app.py", ".github/workflows/renamed.yml")
    assert sonar._needs_scan()


@pytest.fixture
def local_scan(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("SONAR_"):
            monkeypatch.delenv(key)
    Path(".env").write_text(
        "SONAR_ORGANIZATION=example\nSONAR_PROJECT_KEY=project\n"
        "SONAR_PROJECT_NAME='Test Project'\nSONAR_HOST_URL=https://sonarcloud.io\n"
        "SONAR_TOKEN=local-test-value\nUNRELATED_SETTING=private\n"
    )
    Path("coverage.xml").write_text(
        "<coverage><sources><source>.</source></sources></coverage>"
    )
    monkeypatch.setattr(sonar, "_needs_scan", lambda: True)
    monkeypatch.setattr(sonar.shutil, "which", lambda name: name)
    monkeypatch.setattr(
        sonar.subprocess, "check_output", mock.Mock(return_value="main\n")
    )
    run = mock.Mock()
    monkeypatch.setattr(sonar.subprocess, "run", run)
    return run


@pytest.mark.parametrize(
    ("gate", "issues", "expected"), [(0, 0, 0), (3, 0, 3), (0, 1, 1), (0, 2, 2)]
)
def test_both_gates_must_pass(local_scan, monkeypatch, gate, issues, expected):
    monkeypatch.setenv("SONAR_PULL_REQUEST", "42")
    monkeypatch.setenv("SONAR_BRANCH", "wrong")
    local_scan.side_effect = [mock.Mock(returncode=gate), mock.Mock(returncode=issues)]
    assert sonar.main() == expected
    assert local_scan.call_count == (1 if gate else 2)
    scan = local_scan.call_args_list[0]
    args = scan.args[0]
    assert args[0] == "sonar-scanner"
    assert "-Dsonar.qualitygate.wait=true" in args
    assert "-Dsonar.branch.name=main" in args
    assert "-Dsonar.projectName=Test Project" in args
    for call in local_scan.call_args_list:
        env = call.kwargs["env"]
        assert env["SONAR_TOKEN"] == "local-test-value"
        assert env["SONAR_BRANCH"] == "main"
        assert "SONAR_PULL_REQUEST" not in env
        assert "UNRELATED_SETTING" not in env
        assert "local-test-value" not in str(call.args)
    if not gate:
        assert local_scan.call_args.args[0][-1] == "scripts/check_sonar_issues.py"


def test_missing_prerequisites_fail_closed(local_scan, monkeypatch, capsys):
    monkeypatch.setenv("SONAR_TOKEN", "")
    assert sonar.main() == 2
    monkeypatch.setenv("SONAR_TOKEN", "override")
    assert sonar._sonar_environment()["SONAR_TOKEN"] == "override"
    Path("coverage.xml").write_text("<coverage><sources><source/></sources></coverage>")
    assert sonar.main() == 2
    monkeypatch.setattr(sonar.shutil, "which", lambda name: None)
    assert sonar.main() == 2
    local_scan.assert_not_called()
    errors = capsys.readouterr().err
    assert "SONAR_TOKEN" in errors
    assert "coverage.xml" in errors
    assert "sonar-scanner" in errors
    assert "local-test-value" not in errors
