"""Exercise the actual guard, state files and recovery archive boundaries."""

import hashlib
import io
import json
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import guard_workflow as guard
from scripts import persist_workflow_state, update_provider_health
from thejokebot import activity, recovery, state, follow_records
from thejokebot.commands import collect_dashboard_metrics, unfollow

NOW = 1797645600
SOCIAL = "bluesky_follows_and_likes"
POST = "bluesky_post_joke"
ACTIVE = {"run": "101", "attempt": "1", "workflow": SOCIAL, "sha": "a" * 40}


@pytest.fixture
def writer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(state, "STATE_DIR", tmp_path / "state")
    state.save_state(state._default_state(), domains=tuple(state.STATE_FILENAMES))
    activity.LEDGER.write_text('{"history":[],"events":[]}')
    for key, value in {
        "WORKFLOW": SOCIAL,
        "RUN_ID": "101",
        "RUN_ATTEMPT": "1",
        "EVENT_NAME": "schedule",
        "SHA": ACTIVE["sha"],
        "REF": "refs/heads/main",
        "REPOSITORY": "example/test",
        "ENV": "env",
        "OUTPUT": "output",
    }.items():
        monkeypatch.setenv("GITHUB_" + key, value)
    monkeypatch.setattr(guard, "persist", Mock(return_value=True))
    monkeypatch.setattr(guard.time, "time", lambda: NOW)
    monkeypatch.setattr(
        recovery,
        "actions_api",
        Mock(return_value=b'{"created_at":"2026-12-19T02:00:00Z"}'),
    )
    monkeypatch.setenv("TJB_GUARDED", "true")
    return recovery.actions_api


def test_reserve_and_close(writer, monkeypatch):
    guard.main()
    assert "allowed=true" in Path("output").read_text()
    assert activity.take("follow", 23) == 20
    assert activity.take("follow") == 0
    assert activity.take("like") == 1
    assert activity.take("reply", 5) == 5
    monkeypatch.setattr(persist_workflow_state, "persist", Mock())
    assert (
        persist_workflow_state.main(
            [
                "--finish",
                "--branch",
                "main",
                "--commit-message",
                "test",
                "state/operations.json",
            ]
        )
        == 0
    )
    ledger = json.loads(activity.LEDGER.read_text())
    assert ledger["history"][-1]["counts"] == {"follow": 20, "like": 1, "reply": 5}
    assert ledger["events"][-1]["reason"] == "deferred"
    assert not guard.prepare(ACTIVE, NOW + 30, NOW)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/topic")
    with pytest.raises(ValueError, match="main"):
        guard.main()


def test_lost_runner_spends_capacity(writer, monkeypatch):
    assert guard.prepare(ACTIVE, NOW, NOW)
    monkeypatch.setenv("GITHUB_RUN_ID", "999")
    with pytest.raises(ValueError, match="reservation"):
        recovery.finish([])
    writer.return_value = b'{"total_count":0}'
    assert guard.prepare(ACTIVE, NOW + 5500, NOW + 5500)
    ledger = json.loads(activity.LEDGER.read_text())
    assert ledger["events"][-1]["reason"] == "interrupted"
    assert activity.allowances(SOCIAL, ledger["history"], NOW + 6000)["reply"] == 0
    assert (
        activity.allowances(SOCIAL, ledger["history"], NOW + 2 * activity.DAY)["reply"]
        == 6
    )


@pytest.mark.parametrize(
    ("seconds_early", "expected"),
    [(8, None), (900, None), (901, "daily limit")],
)
def test_posting_tolerance(seconds_early, expected):
    posts = [NOW - hours * 3600 for hours in (4, 8, 12, 16, 20)]
    posts.append(NOW - 86400 + seconds_early)
    assert activity.decision(POST, NOW, NOW, [], posts) == expected


def test_spacing_and_expiry(writer):
    assert activity.decision(POST, NOW, NOW - 8000, [], []) == "expired"
    assert activity.decision(POST, NOW, NOW, [], [NOW - 12000] * 6) == "daily limit"
    assert activity.decision(POST, NOW, NOW, [], [NOW - 600]) == "spacing"
    assert activity.decision(POST, NOW, NOW, [], [NOW - 10800]) is None
    monthly = "bluesky_unfollow"
    assert activity.decision(monthly, NOW, NOW, [], []) is None
    assert (
        activity.decision(
            monthly, NOW, NOW, [{"at": NOW - 100, "workflow": monthly}], []
        )
        == "monthly limit"
    )
    state.update_state(
        lambda s: s["posting"].update(pending={"created_at": "2026-12-19T02:00:00Z"}),
        domains="posting",
    )
    assert not guard.prepare(dict(ACTIVE, workflow=POST), NOW, NOW)


def archive(content, name="recovery.json"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr(name, content)
    return buffer.getvalue()


def responses(raw, branch="main"):
    meta = {
        "id": 33,
        "expired": False,
        "name": "checkpoint-101-1",
        "size_in_bytes": len(raw),
        "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
    }
    source = {
        "head_branch": branch,
        "path": f".github/workflows/{SOCIAL}.yml",
        "head_sha": ACTIVE["sha"],
        "head_repository": {"full_name": "example/test"},
    }
    return [
        json.dumps({"total_count": 1, "artifacts": [meta]}),
        json.dumps(source),
        raw,
    ]


def test_recovery_preserves_other_sections(writer, monkeypatch):
    guard.prepare(ACTIVE, NOW, NOW)
    path = Path("state/social_state.json")
    original = path.read_bytes()
    state.update_state(
        lambda s: state.record_unfollow(s, "did:plc:testing"), domains="social"
    )
    with monkeypatch.context() as ctx:
        ctx.setattr(subprocess, "check_output", lambda args: original)
        recovery.stage(ACTIVE, [str(path)])
    data = recovery.BUNDLE.read_bytes()
    assert b"did:plc:testing" not in data
    path.write_bytes(original)
    state.update_state(
        lambda s: s["follow_fellows"].update(tag_offset=5), domains="social"
    )
    writer.side_effect = responses(archive(data))
    assert guard.prepare(ACTIVE, NOW + 5500, NOW + 5500)
    latest = state.load_state(required="social")
    assert latest["follow_fellows"]["tag_offset"] == 5
    assert "did:plc:testing" in state.get_unfollowed_dids(latest)
    writer.side_effect = responses(archive(data))
    assert recovery.restore(ACTIVE) == [str(path)]
    state.update_state(
        lambda s: state.record_unfollow(s, "did:plc:new"), domains="social"
    )
    writer.side_effect = responses(archive(data))
    with pytest.raises(ValueError, match="diverged"):
        recovery.restore(ACTIVE)


def test_untrusted_archives_stop_before_write(writer):
    raw = archive(b"{}")
    wrong_digest = responses(raw)
    wrong_digest[-1] = b"invalid"
    for sequence in [
        responses(raw, "other"),
        wrong_digest,
        responses(archive(b"{}", "wrong")),
        responses(raw),
    ]:
        writer.side_effect = sequence
        with pytest.raises(ValueError):
            recovery.restore(ACTIVE)
    with pytest.raises(ValueError, match="section"):
        recovery._merge("posting", {"provider": {}})
    writer.side_effect = [
        b'{"total_count":1,"artifacts":[{"expired":true,"name":"checkpoint-101-1"}]}'
    ]
    assert recovery.restore(ACTIVE) == []


def test_batched_follow_and_unfollow(writer, monkeypatch):
    guard.prepare(ACTIVE, NOW, NOW)
    client = Mock()
    client.me.did = "did:plc:me"
    did = "did:plc:target"
    push = Mock()
    monkeypatch.setattr(subprocess, "run", push)
    assert follow_records.reserve_batch(client, [did], "interaction", False) == 1
    push.assert_called_once()
    latest = state.load_state(required="social")
    assert did in latest["follow_tracking"]["pending_follows"]
    uri = f"at://{client.me.did}/app.bsky.graph.follow/key"
    monkeypatch.setattr(unfollow, "_unfollow_one", lambda *args: (False, True))
    unfollow._execute_unfollow_loop(client, latest, [did], {did: uri}, False, 0, 0, 0)
    monkeypatch.setattr(follow_records, "_record_at_key", lambda *args: None)
    latest = state.load_state(required="social")
    follow_records.reconcile_pending_follows(client, latest)
    assert did in state.get_unfollowed_dids(state.load_state(required="social"))
    follow_records.reconcile_unfollows(client, latest)
    latest["unfollow_history"]["pending"] = {did: "wrong"}
    with pytest.raises(ValueError, match="account"):
        follow_records.reconcile_unfollows(client, latest)


def test_passive_health_and_dashboard(writer, monkeypatch):
    guard.prepare(ACTIVE, NOW, NOW)
    activity.observe_providers(
        [{"name": "jokeapi", "counts": {"fetches": 1, "candidates": 1}}]
    )
    observation = json.loads(Path(".agent-tmp/providers.json").read_text())
    probe = Mock(return_value={"success": True, "check_at": NOW})
    monkeypatch.setattr(update_provider_health, "check_provider_health", probe)
    update_provider_health.refresh(observation, NOW)
    assert probe.call_count == len(update_provider_health.ALL_PROVIDERS) - 1
    probe.reset_mock()
    update_provider_health.refresh({"jokeapi": False}, NOW + 1)
    probe.assert_not_called()
    assert (
        state.load_state()["provider"]["health_checks"]["jokeapi"][
            "consecutive_failures"
        ]
        == 1
    )
    metrics = {"automation": {"alerts": []}}
    monkeypatch.setattr(
        collect_dashboard_metrics.api_usage_report,
        "public_report",
        Mock(side_effect=ValueError),
    )
    now = datetime.fromtimestamp(NOW, timezone.utc)
    collect_dashboard_metrics._optional_metrics(metrics, now)
    assert metrics["automation"]["alerts"][-1]["reason"] == "pending"
    activity.LEDGER.unlink()
    collect_dashboard_metrics._optional_metrics(metrics, now)
    assert metrics["automation"]["alerts"][-1]["kind"] == "monitor_unavailable"


def test_exhaustion_preserves_scan_boundaries(writer, monkeypatch):
    from thejokebot.commands import interaction_likes, joke_requests

    guard.prepare(ACTIVE, NOW, NOW)
    activity.take("like", 10)
    activity.take("reply", 6)
    client = Mock()
    saved = state.load_state()
    notification = {
        "author": {"did": "did:plc:example"},
        "reason": "reply",
        "uri": "test",
        "cid": "cid",
        "indexed_at": datetime.fromtimestamp(NOW, timezone.utc).isoformat(),
    }
    client.app.bsky.notification.list_notifications.return_value = {
        "notifications": [notification]
    }
    assert interaction_likes.like_replies(client, saved, False, 0) == 0
    assert state.get_likes_last_checked_at(saved) is None
    checkpoint = state.get_joke_request_checkpoint(saved)
    monkeypatch.setattr(
        joke_requests, "_collect_notifications", Mock(return_value=[notification])
    )
    monkeypatch.setattr(
        joke_requests,
        "request_candidate",
        Mock(return_value=("uri", "cid", "root", "cid")),
    )
    monkeypatch.setattr(
        joke_requests, "_request_has_bot_reply", Mock(return_value=False)
    )
    assert joke_requests.reply_to_joke_requests(client, "bot", saved, False) == 0
    assert state.get_joke_request_checkpoint(saved) == checkpoint
    client.app.bsky.feed.like.create.assert_not_called()
    client.send_post.assert_not_called()


def test_recovery_api(monkeypatch):
    with monkeypatch.context() as ctx:
        ctx.setenv("GITHUB_REPOSITORY", "example/test")
        request = Mock(return_value=b"{}")
        ctx.setattr(subprocess, "check_output", request)
        assert recovery.actions_api("runs/101") == b"{}"
        assert request.call_args.args[0][-1] == "repos/example/test/actions/runs/101"


def test_wrong_subject_blocks_unfollow_recovery(writer, monkeypatch):
    client = Mock()
    client.me.did = "did:plc:me"
    uri = "at://did:plc:me/app.bsky.graph.follow/key"
    working = state.load_state()
    working["unfollow_history"]["pending"] = {"did:plc:person": uri}
    record = {"uri": uri, "value": {"subject": "did:plc:other"}}
    monkeypatch.setattr(follow_records, "_record_at_key", Mock(return_value=record))
    with pytest.raises(ValueError, match="mismatch"):
        follow_records.reconcile_unfollows(client, working)
    record["value"]["subject"] = "did:plc:person"
    with pytest.raises(RuntimeError, match="changed"):
        follow_records.reconcile_unfollows(client, working)


def test_optional_observation_write_failure(writer, monkeypatch, capsys):
    monkeypatch.setattr(Path, "write_text", Mock(side_effect=OSError))
    activity.observe_providers([])
    assert "unavailable" in capsys.readouterr().out


def test_partial_report_stage_preserves_reservation(writer, monkeypatch):
    guard.prepare(dict(ACTIVE, workflow="bluesky_process_reports"), NOW, NOW)
    stage = Mock()
    monkeypatch.setattr(recovery, "stage", stage)
    monkeypatch.setattr(persist_workflow_state, "persist", Mock())
    assert (
        persist_workflow_state.main(
            [
                "--stage-recovery",
                "--branch",
                "main",
                "--commit-message",
                "reports",
                "state/moderation_state.json",
            ]
        )
        == 0
    )
    assert stage.call_args.args[0]["workflow"] == "bluesky_process_reports"
    assert json.loads(activity.LEDGER.read_text())["active"]["run"] == "101"
