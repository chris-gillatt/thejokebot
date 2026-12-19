from types import SimpleNamespace
from unittest.mock import Mock
import subprocess

import pytest
from atproto_client.exceptions import BadRequestError
from atproto_client.request import Response

from thejokebot import posting_intent, state
from thejokebot.commands import post_joke


@pytest.fixture
def workflow(monkeypatch):
    saved = state._default_state()
    client = Mock()
    client.me.did = "did:plc:test"
    client.get_current_time_iso.return_value = "2026-12-18T20:05:46.000Z"
    push = Mock()
    monkeypatch.setenv("TJB_POSTING_RUN_ID", "123")
    monkeypatch.setattr(state, "load_state", lambda **kwargs: saved)
    monkeypatch.setattr(
        state, "update_state", lambda operation, **kwargs: operation(saved)
    )
    monkeypatch.setattr(post_joke, "login_client", lambda: (client, None))
    monkeypatch.setattr(
        post_joke, "pick_joke", lambda *args, **kwargs: ("Test", "VGVzdA==")
    )
    monkeypatch.setattr(posting_intent.subprocess, "run", push)

    def create(repo, record, rkey):
        push.assert_called_once()
        uri = f"at://{repo}/app.bsky.feed.post/{rkey}"
        assert saved["posting"]["pending"]["uri"] == uri
        client.com.atproto.repo.get_record.return_value = SimpleNamespace(
            uri=uri,
            cid="cid",
            value=record.model_dump(by_alias=True, exclude_none=True),
        )
        return SimpleNamespace(uri=uri, cid="cid")

    client.app.bsky.feed.post.create.side_effect = create
    return saved, client, push


def test_completed_run_is_idempotent(workflow):
    saved, client, _ = workflow
    post_joke.main()
    post_joke.main()
    client.app.bsky.feed.post.create.assert_called_once()
    assert saved["posted_jokes"][0]["run_id"] == "123"
    assert "pending" not in saved["posting"]


def test_runner_loss_recovered_before_selection(workflow, monkeypatch):
    saved, client, _ = workflow
    with monkeypatch.context() as context:
        context.setattr(
            post_joke, "_apply_posting_state_updates", Mock(side_effect=OSError)
        )
        with pytest.raises(OSError):
            post_joke.main()
    post_joke.main()
    assert saved["posted_jokes"][0]["ts"] == 1797624346
    assert saved["posted_jokes"][0]["b64"] == "VGVzdA=="
    assert saved["posting"] == {"tag_offset": 1}
    client.app.bsky.feed.post.create.assert_called_once()


def test_failed_reservation_blocks_send(workflow):
    saved, client, push = workflow
    push.side_effect = subprocess.CalledProcessError(1, "persist")
    with pytest.raises(subprocess.CalledProcessError):
        post_joke.main()
    client.app.bsky.feed.post.create.assert_not_called()
    pending = saved["posting"]["pending"]
    with pytest.raises(ValueError, match="requires reconciliation"):
        posting_intent._reserve(saved, pending)
    with pytest.raises(ValueError, match="changed before"):
        posting_intent.complete(saved, "wrong")
    with pytest.raises(ValueError, match="changed during"):
        posting_intent._recover(saved, {}, None, 5)
    with pytest.raises(ValueError, match="another account"):
        posting_intent.reconcile(client, {"uri": "wrong"}, 5)
    read = client.com.atproto.repo.get_record
    read.return_value = None
    with pytest.raises(ValueError, match="Missing"):
        posting_intent.reconcile(client, pending, 5)
    read.side_effect = BadRequestError(
        Response(False, 400, {"error": "InvalidRequest"}, {})
    )
    with pytest.raises(BadRequestError):
        posting_intent.reconcile(client, pending, 5)
    read.side_effect = BadRequestError(
        Response(False, 400, {"error": "RecordNotFound"}, {})
    )
    posting_intent.reconcile(client, pending, 5)
    assert "pending" not in saved["posting"]


def test_unverified_record_stops_publication(workflow):
    saved, client, _ = workflow
    posting_intent.publish(client, "123", "Test\n\n#tag", [], "fallback", None)
    existing = client.com.atproto.repo.get_record.return_value
    existing.cid = ""
    with pytest.raises(ValueError, match="receipt"):
        post_joke.main()
    existing.cid = "cid"
    existing.value["text"] = "Other"
    with pytest.raises(ValueError, match="differs"):
        post_joke.main()
    assert saved["posting"]["pending"]
    assert not saved["posted_jokes"]
