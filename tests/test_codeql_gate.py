"""Check local CodeQL results before allowing preflight to succeed."""

import json

import pytest

from scripts import check_codeql_results as gate


@pytest.fixture
def report(tmp_path, monkeypatch):
    path = tmp_path / "results.sarif"
    monkeypatch.setattr(gate, "REPORT", path)
    return path


def _run(*results):
    return {
        "tool": {"driver": {"name": "CodeQL"}},
        "invocations": [{"executionSuccessful": True}],
        "results": list(results),
    }


def test_requires_zero_findings_across_all_runs(report, capsys):
    report.write_text(json.dumps({"runs": [_run(), _run()]}))
    assert gate.main() == 0
    note = {"ruleId": "py/empty-except", "level": "note"}
    warning = {"ruleId": "py/file-not-closed", "level": "warning"}
    report.write_text(json.dumps({"runs": [_run(), _run(note, warning), _run(note)]}))
    assert gate.main() == 1
    errors = capsys.readouterr().err
    assert "3 CodeQL finding(s)" in errors
    assert "py/empty-except: 2" in errors
    assert "py/file-not-closed: 1" in errors


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"runs": []},
        {"runs": [_run() | {"tool": {"driver": {"name": "other"}}}]},
        {"runs": [_run() | {"invocations": []}]},
        {"runs": [_run(), _run() | {"invocations": [{"executionSuccessful": False}]}]},
        {"runs": [_run() | {"results": {}}]},
        {"runs": [_run({})]},
    ],
)
def test_invalid_or_incomplete_reports_fail(report, payload):
    report.write_text(json.dumps(payload))
    assert gate.main() == 2


def test_missing_or_unreadable_report_fails(report):
    assert gate.main() == 2
    report.write_text("{")
    assert gate.main() == 2
