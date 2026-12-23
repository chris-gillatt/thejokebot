"""Exercise social checkpoints with real state files and stale working snapshots."""

import copy
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import pytest
import requests
from atproto import models
from atproto_client.exceptions import BadRequestError
from atproto_client.request import Response

from thejokebot import blocks, follow_records, state_transactions, state
from thejokebot.commands import follow_back, follow_interactors, interaction_likes
from thejokebot.commands import (
    joke_requests,
    manage_starter_pack,
    starter_pack_attribution,
)


@pytest.fixture
def social_file(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_DIR", tmp_path / "state")
    state.save_state(state._default_state(), domains=("posting", "social"))
    for module in (interaction_likes, follow_records):
        monkeypatch.setattr(module, "retry_network_call", lambda fn, description: fn())
    return tmp_path / "state" / "social_state.json"


def _api_error(status: int, error: str) -> BadRequestError:
    return BadRequestError(Response(False, status, {"error": error}, {}))


def test_social_state_round_trips_encoded_identifiers(social_file):
    did = "did:plc:subject"
    uri = f"at://{did}/app.bsky.feed.post/post"
    payload = {
        "follow_grace": {"entries": [{"did": did, "followed_at": 123}]},
        "liked_replies": {"liked_uris": [uri]},
        "repost_reviews": {
            "candidates": {uri: {"author_did": did, "label": "b64: Café"}}
        },
    }
    original = state.load_state()
    original.update(payload)
    state.save_state(original, domains="social")

    state.update_state(
        lambda latest: latest["follow_tracking"].update(following_snapshot_dids=[did]),
        domains="social",
    )
    encoded = social_file.read_text(encoding="utf-8")
    assert did not in encoded
    stored = json.loads(encoded)
    assert stored["follow_grace"]["entries"][0]["did"] == "b64:ZGlkOnBsYzpzdWJqZWN0"
    assert stored["follow_grace"]["entries"][0]["followed_at"] == 123

    restored = state.load_state()
    assert restored["repost_reviews"] == original["repost_reviews"]
    assert state.get_following_snapshot_dids(restored) == {did}
    assert state.get_follow_grace_dids(restored, cutoff_ts=0) == {did}
    assert state.get_liked_reply_uris(restored) == {uri}
    state.save_state(restored, domains="social")
    assert social_file.read_text(encoding="utf-8") == encoded


def test_conflicting_plaintext_and_encoded_keys_prevent_social_write(social_file):
    payload = {
        "_did_encoding": "base64",
        "repost_reviews": {
            "candidates": {"did:plc:subject": 1, "b64:ZGlkOnBsYzpzdWJqZWN0": 2}
        },
    }
    raw = json.dumps(payload)
    social_file.write_text(raw, encoding="utf-8")
    mutator = mock.Mock()

    with pytest.raises(state.StateReadError, match="Duplicate key"):
        state.update_state(mutator, domains="social")

    mutator.assert_not_called()
    assert social_file.read_text(encoding="utf-8") == raw


@pytest.mark.parametrize(
    "raw",
    [
        '{"follow_grace": {"entries": [{"did": "did:plc:subject"}]}}',
        '{"_did_encoding": "unknown"}',
    ],
)
def test_missing_or_unknown_social_encoding_is_rejected(social_file, raw):
    social_file.write_text(raw, encoding="utf-8")
    mutator = mock.Mock()

    with pytest.raises(
        state.StateReadError, match="Social state requires _did_encoding"
    ):
        state.update_state(mutator, domains="social")

    mutator.assert_not_called()
    assert social_file.read_text(encoding="utf-8") == raw


def test_block_lookup_only_swallows_record_not_found(monkeypatch):
    client = mock.Mock()
    monkeypatch.setattr(blocks, "retry_network_call", lambda call, description: call())
    client.com.atproto.repo.get_record.side_effect = _api_error(400, "RecordNotFound")

    assert blocks._block_record_at_key(client, "did:plc:bot", "2abc") is None

    client.com.atproto.repo.get_record.side_effect = _api_error(400, "InvalidRequest")
    with pytest.raises(BadRequestError):
        blocks._block_record_at_key(client, "did:plc:bot", "2abc")


def test_block_receipt_validation_accepts_typed_values_and_rejects_mismatches():
    repo_did = "did:plc:bot"
    did = "did:plc:subject"
    rkey = blocks._block_rkey(repo_did, did)
    uri = f"at://{repo_did}/app.bsky.graph.block/{rkey}"
    record = models.AppBskyGraphBlock.Record(
        subject=did,
        created_at="2026-11-10T00:00:00Z",
    )
    blocks._verify_block_record({"uri": uri, "value": record}, repo_did, did, rkey)
    blocks._verify_block_response({"uri": uri, "cid": "block-cid"}, repo_did, rkey)

    for receipt in (
        {"uri": "at://did:plc:other/app.bsky.graph.block/2abc", "value": record},
        {"uri": uri, "value": None},
        {
            "uri": uri,
            "value": models.AppBskyGraphBlock.Record(
                subject="did:plc:other",
                created_at="2026-11-10T00:00:00Z",
            ),
        },
    ):
        with pytest.raises(ValueError):
            blocks._verify_block_record(receipt, repo_did, did, rkey)

    with pytest.raises(ValueError):
        blocks._verify_block_response({"uri": uri, "cid": ""}, repo_did, rkey)


def test_block_create_short_circuits_when_exact_record_exists(monkeypatch):
    client = mock.Mock()
    repo_did = "did:plc:bot"
    did = "did:plc:subject"
    rkey = blocks._block_rkey(repo_did, did)
    existing = {
        "uri": f"at://{repo_did}/app.bsky.graph.block/{rkey}",
        "value": models.AppBskyGraphBlock.Record(
            subject=did,
            created_at="2026-11-10T00:00:00Z",
        ),
    }
    monkeypatch.setattr(blocks, "_block_record_at_key", lambda *args: existing)

    blocks._create_or_reconcile_block(client, repo_did, did, mock.Mock())

    client.app.bsky.graph.block.create.assert_not_called()


@pytest.mark.parametrize("lookup_result", [RuntimeError("read failed"), None])
def test_block_create_failure_is_preserved_when_reconciliation_is_uncertain(
    monkeypatch, lookup_result
):
    client = mock.Mock()
    repo_did = "did:plc:bot"
    did = "did:plc:subject"
    create_error = TimeoutError("create response lost")
    client.app.bsky.graph.block.create.side_effect = create_error
    lookup_side_effect: list[Exception | None] = [None]
    if isinstance(lookup_result, Exception):
        lookup_side_effect.append(lookup_result)
    else:
        lookup_side_effect.append(None)
    monkeypatch.setattr(
        blocks,
        "_block_record_at_key",
        mock.Mock(side_effect=lookup_side_effect),
    )

    with pytest.raises(TimeoutError) as raised:
        blocks._create_or_reconcile_block(client, repo_did, did, mock.Mock())

    assert raised.value is create_error


def test_like_lookup_only_swallows_record_not_found(monkeypatch):
    client = mock.Mock()
    monkeypatch.setattr(
        interaction_likes, "retry_network_call", lambda call, description: call()
    )
    client.com.atproto.repo.get_record.side_effect = _api_error(400, "RecordNotFound")

    assert interaction_likes._like_record_at_key(client, "did:plc:bot", "2abc") is None

    client.com.atproto.repo.get_record.side_effect = _api_error(400, "InvalidRequest")
    with pytest.raises(BadRequestError):
        interaction_likes._like_record_at_key(client, "did:plc:bot", "2abc")


def test_like_receipt_validation_accepts_typed_values_and_rejects_mismatches():
    repo_did = "did:plc:bot"
    uri = "at://did:plc:subject/app.bsky.feed.post/3abc"
    cid = "post-cid"
    rkey = interaction_likes._like_rkey(uri)
    like_uri = f"at://{repo_did}/app.bsky.feed.like/{rkey}"
    record = models.AppBskyFeedLike.Record(
        subject=models.ComAtprotoRepoStrongRef.Main(uri=uri, cid=cid),
        created_at="2026-11-10T00:00:00Z",
    )
    interaction_likes._verify_like_record(
        {"uri": like_uri, "value": record}, repo_did, rkey, uri, cid
    )

    for receipt in (
        {"uri": "at://did:plc:other/app.bsky.feed.like/2abc", "value": record},
        {"uri": like_uri, "value": None},
        {"uri": like_uri, "value": "invalid"},
        {
            "uri": like_uri,
            "value": {
                "$type": "app.bsky.feed.like",
                "subject": {
                    "uri": "at://did:plc:other/app.bsky.feed.post/3abc",
                    "cid": cid,
                },
            },
        },
    ):
        with pytest.raises(ValueError):
            interaction_likes._verify_like_record(receipt, repo_did, rkey, uri, cid)

    with pytest.raises(ValueError):
        interaction_likes._verify_like_record(
            {"uri": like_uri}, repo_did, rkey, uri, cid
        )


def test_like_create_short_circuits_when_exact_record_exists(monkeypatch):
    client = mock.Mock()
    repo_did = "did:plc:bot"
    uri = "at://did:plc:subject/app.bsky.feed.post/3abc"
    cid = "post-cid"
    rkey = interaction_likes._like_rkey(uri)
    existing = {
        "uri": f"at://{repo_did}/app.bsky.feed.like/{rkey}",
        "value": models.AppBskyFeedLike.Record(
            subject=models.ComAtprotoRepoStrongRef.Main(uri=uri, cid=cid),
            created_at="2026-11-10T00:00:00Z",
        ),
    }
    client.me.did = repo_did
    monkeypatch.setattr(
        interaction_likes, "_like_record_at_key", lambda *args: existing
    )

    interaction_likes._create_or_reconcile_like(client, uri, cid)

    client.app.bsky.feed.like.create.assert_not_called()


@pytest.mark.parametrize("lookup_result", [RuntimeError("read failed"), None])
def test_like_create_failure_is_preserved_when_reconciliation_is_uncertain(
    monkeypatch, lookup_result
):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    create_error = TimeoutError("create response lost")
    client.app.bsky.feed.like.create.side_effect = create_error
    lookup_side_effect: list[Exception | None] = [None]
    if isinstance(lookup_result, Exception):
        lookup_side_effect.append(lookup_result)
    else:
        lookup_side_effect.append(None)
    monkeypatch.setattr(
        interaction_likes,
        "_like_record_at_key",
        mock.Mock(side_effect=lookup_side_effect),
    )

    with pytest.raises(TimeoutError) as raised:
        interaction_likes._create_or_reconcile_like(
            client, "at://did:plc:subject/app.bsky.feed.post/3abc", "post-cid"
        )

    assert raised.value is create_error


def test_like_create_rejects_mismatched_receipt(monkeypatch):
    client = mock.Mock()
    repo_did = "did:plc:bot"
    uri = "at://did:plc:subject/app.bsky.feed.post/3abc"
    client.me.did = repo_did
    monkeypatch.setattr(interaction_likes, "_like_record_at_key", lambda *args: None)
    client.app.bsky.feed.like.create.return_value = SimpleNamespace(
        uri="at://did:plc:other/app.bsky.feed.like/2abc", cid="like-cid"
    )

    with pytest.raises(ValueError):
        interaction_likes._create_or_reconcile_like(client, uri, "post-cid")


def test_starter_pack_record_not_found_and_other_api_errors_are_distinguished(
    monkeypatch,
):
    client = mock.Mock()
    monkeypatch.setattr(
        manage_starter_pack, "retry_network_call", lambda call, description: call()
    )
    client.com.atproto.repo.get_record.side_effect = _api_error(400, "RecordNotFound")

    assert (
        manage_starter_pack._fetch_existing_created_at(client, "did:plc:bot", "2abc")
        is None
    )

    client.com.atproto.repo.get_record.side_effect = _api_error(400, "InvalidRequest")
    with pytest.raises(BadRequestError):
        manage_starter_pack._fetch_existing_created_at(client, "did:plc:bot", "2abc")


def test_starter_pack_upsert_validates_dict_receipt_and_configured_key():
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    source_list_uri = "at://did:plc:bot/app.bsky.graph.list/3abc"
    target_rkey = "3mkrjdntf7x2l"
    target_uri = f"at://did:plc:bot/app.bsky.graph.starterpack/{target_rkey}"
    client.com.atproto.repo.put_record.return_value = {
        "uri": target_uri,
        "cid": "starter-pack-cid",
    }
    client.com.atproto.repo.get_record.return_value = {
        "value": {"createdAt": "2026-01-01T00:00:00Z"}
    }

    assert (
        manage_starter_pack.upsert_starter_pack_record(
            client,
            {
                "name": "Pack",
                "description": "Desc",
                "record_key": target_rkey,
                "starter_pack_uri": "",
            },
            source_list_uri,
            dry_run=False,
        )
        == target_uri
    )

    assert client.com.atproto.repo.put_record.call_args.args[0]["rkey"] == target_rkey


def test_starter_pack_upsert_rejects_mismatched_receipt():
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    client.com.atproto.repo.get_record.return_value = {
        "value": {"createdAt": "2026-01-01T00:00:00Z"}
    }
    client.com.atproto.repo.put_record.return_value = {
        "uri": "at://did:plc:other/app.bsky.graph.starterpack/3abc",
        "cid": "starter-pack-cid",
    }

    with pytest.raises(ValueError):
        manage_starter_pack.upsert_starter_pack_record(
            client,
            {
                "name": "Pack",
                "description": "Desc",
                "record_key": "3mkrjdntf7x2l",
                "starter_pack_uri": "",
            },
            "at://did:plc:bot/app.bsky.graph.list/3abc",
            dry_run=False,
        )


def test_like_checkpoint_merges_newer_receipts_and_unrelated_fields(social_file):
    stale = state.load_state()

    def other_work(latest):
        state.record_liked_reply_uri(latest, "other-like")
        state.record_replied_joke_request_uri(latest, "other-request")
        latest["follow_fellows"]["feed_offset"] = 10

    state.update_state(other_work, domains="social")
    interaction_likes._checkpoint_likes(stale, {"our-like"})
    latest = state.load_state()
    assert state.get_liked_reply_uris(latest) == {"our-like", "other-like"}
    assert state.get_replied_joke_request_uris(latest) == {"other-request"}
    assert latest["follow_fellows"]["feed_offset"] == 10


def test_reply_receipts_update_both_domains_without_replacing_them(social_file):
    stale = state.load_state()

    def other_work(latest):
        state.advance_posting_tag_offset(latest, 2, 10)
        state.record_liked_reply_uri(latest, "other-like")

    state.update_state(other_work, domains=("posting", "social"))
    joke_requests._checkpoint_reply(stale, "request", pool_size=10)
    latest = state.load_state()
    assert state.get_posting_tag_offset(latest) == 3
    assert state.get_replied_joke_request_uris(latest) == {"request"}
    assert state.get_liked_reply_uris(latest) == {"other-like"}
    joke_requests._checkpoint_reply(state._default_state(), "request", pool_size=10)
    assert state.get_posting_tag_offset(state.load_state()) == 3


@pytest.mark.parametrize(
    "upper,expected,boundary",
    [(90, 100, {"existing"}), (100, 100, {"existing", "ours"}), (110, 110, {"ours"})],
)
def test_request_checkpoints_never_regress(social_file, upper, expected, boundary):
    stale = state.load_state()
    state.update_state(
        lambda latest: state.set_joke_request_checkpoint(latest, 100, {"existing"}),
        domains="social",
    )
    joke_requests._checkpoint_scan(stale, upper, {"ours"})
    assert state.get_joke_request_checkpoint(state.load_state()) == (expected, boundary)


def test_likes_survive_later_page_failure_and_duplicate_run(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    client.com.atproto.repo.get_record.return_value = None
    notification = {
        "reason": "reply",
        "uri": "our-like",
        "cid": "cid",
        "indexed_at": datetime.now(timezone.utc).isoformat(),
        "record": {"text": "hello"},
    }
    page = SimpleNamespace(notifications=[notification], cursor="next")
    client.app.bsky.notification.list_notifications.side_effect = [
        page,
        requests.RequestException("offline"),
    ]

    def create_like(*, repo, record, rkey):
        state.update_state(
            lambda latest: latest["follow_fellows"].update(feed_offset=10),
            domains="social",
        )
        return SimpleNamespace(
            uri=f"at://{repo}/app.bsky.feed.like/{rkey}", cid="like-cid"
        )

    client.app.bsky.feed.like.create.side_effect = create_like
    assert interaction_likes.like_replies(client, state.load_state(), False, 0) == 1
    assert state.get_liked_reply_uris(state.load_state()) == {"our-like"}
    assert state.get_likes_last_checked_at(state.load_state()) is None
    assert state.load_state()["follow_fellows"]["feed_offset"] == 10
    client.app.bsky.notification.list_notifications.side_effect = [
        SimpleNamespace(notifications=[notification], cursor=None)
    ]
    assert interaction_likes.like_replies(client, state.load_state(), False, 0) == 0
    client.app.bsky.feed.like.create.assert_called_once()
    assert state.get_likes_last_checked_at(state.load_state()) is not None


def test_failed_transaction_does_not_mutate_working_state(social_file):
    working = state.load_state()
    before = copy.deepcopy(working)
    social_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(state.StateReadError):
        state_transactions.apply(
            working, lambda latest: state.record_liked_reply_uri(latest, "new")
        )
    assert working == before
    assert social_file.read_text(encoding="utf-8") == "{broken"


def test_checkpoint_validation_error_cannot_be_swallowed_as_api_error(social_file):
    working = state.load_state()
    before = copy.deepcopy(working)
    with mock.patch.object(
        state, "update_state", side_effect=ValueError("invalid state")
    ):
        with pytest.raises(state_transactions.CheckpointError):
            state_transactions.apply(
                working, lambda latest: state.record_liked_reply_uri(latest, "new")
            )
    assert working == before


def test_follow_receipts_preserve_newer_social_fields(social_file):
    stale = state.load_state()
    client = mock.Mock()
    client.me.did = "did:plc:bot"

    def missing_record(params):
        raise BadRequestError(Response(False, 400, {"error": "RecordNotFound"}, {}))

    def create_record(*, repo, record, rkey):
        return SimpleNamespace(
            uri=f"at://{repo}/app.bsky.graph.follow/{rkey}", cid="follow-cid"
        )

    client.com.atproto.repo.get_record.side_effect = missing_record
    client.app.bsky.graph.follow.create.side_effect = create_record
    state.update_state(
        lambda latest: state.record_liked_reply_uri(latest, "other-like"),
        domains="social",
    )
    follow_records.follow_account(client, stale, "did:plc:interactor", "interaction")
    follow_back._follow_candidates(
        client,
        stale,
        ["follower"],
        False,
        0,
        set(),
        {"follow_back_added": 0, "failed": 0},
    )
    latest = state.load_state()
    assert "did:plc:interactor" in state.get_follow_grace_dids(latest)
    assert len(state.get_acquisition_cohorts(latest)["members"]) == 2
    assert state.get_liked_reply_uris(latest) == {"other-like"}


def test_follow_rkey_is_a_deterministic_tid():
    first = follow_records._follow_rkey("did:plc:subject")
    assert first == follow_records._follow_rkey("did:plc:subject")
    assert first != follow_records._follow_rkey("did:plc:other")
    assert len(first) == 13
    assert first[0] in "234567abcdefghij"
    assert set(first) <= set("234567abcdefghijklmnopqrstuvwxyz")


def test_pending_follow_intent_must_be_well_formed(social_file):
    latest = state._default_state()
    latest["follow_tracking"]["pending_follows"]["did:plc:subject"] = "invalid"

    with pytest.raises(ValueError, match="Invalid pending follow intent"):
        follow_records._prepare_intent(
            latest, "did:plc:bot", "did:plc:subject", "followback"
        )


def test_follow_receipt_validation_rejects_malformed_values(social_file):
    valid_record = models.AppBskyGraphFollow.Record(
        subject="did:plc:subject",
        created_at="2026-11-09T00:00:00Z",
    )
    assert follow_records._normalise_follow_record(valid_record)["subject"] == (
        "did:plc:subject"
    )

    with pytest.raises(ValueError, match="unexpected value"):
        follow_records._normalise_follow_record(None)
    with pytest.raises(ValueError, match="malformed"):
        follow_records._normalise_follow_record(
            {
                "$type": "app.bsky.graph.follow",
                "createdAt": "2026-11-09T00:00:00Z",
            }
        )

    intent = follow_records._build_intent(
        "did:plc:bot", "did:plc:subject", "followback"
    )
    response = {
        "uri": intent["uri"],
        "cid": "follow-cid",
        "value": {
            "$type": "app.bsky.graph.follow",
            "subject": "did:plc:other",
            "createdAt": intent["record"]["createdAt"],
        },
    }
    with pytest.raises(ValueError, match="does not match"):
        follow_records._verify_record_response(response, intent)
    with pytest.raises(ValueError, match="has no value"):
        follow_records._verify_existing_record(
            {"uri": intent["uri"], "cid": "follow-cid"}, intent
        )


def test_non_missing_bad_request_during_follow_read_is_not_swallowed(social_file):
    client = mock.Mock()
    client.com.atproto.repo.get_record.side_effect = BadRequestError(
        Response(False, 400, {"error": "InvalidRequest"}, {})
    )
    intent = follow_records._build_intent(
        "did:plc:bot", "did:plc:subject", "followback"
    )

    with pytest.raises(BadRequestError):
        follow_records._record_at_key(client, "did:plc:bot", intent)


def test_unknown_follow_source_is_rejected_before_state_access(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"

    with mock.patch.object(state, "load_state") as load_state:
        with pytest.raises(ValueError, match="Unknown follow source"):
            follow_records.follow_account(client, None, "did:plc:subject", "unknown")

    load_state.assert_not_called()


def test_checkpoint_ignores_absent_intent_and_rejects_changed_intent(social_file):
    did = "did:plc:subject"
    intent = follow_records._build_intent("did:plc:bot", did, "starter_pack")
    follow_records._checkpoint_follow(state._default_state(), did, intent)

    changed = dict(intent, source="followback")

    def apply_changed_intent(working, operation, *, domains):
        working["follow_tracking"]["pending_follows"][did] = changed
        operation(working)

    with mock.patch.object(
        follow_records.state_transactions, "apply", side_effect=apply_changed_intent
    ):
        with pytest.raises(ValueError, match="changed during reconciliation"):
            follow_records._checkpoint_follow(state._default_state(), did, intent)


def test_existing_pending_follow_is_verified_without_another_create(social_file):
    did = "did:plc:subject"
    intent = follow_records._build_intent("did:plc:bot", did, "discovery")
    state.update_state(
        lambda latest: latest["follow_tracking"]["pending_follows"].update(
            {did: intent}
        ),
        domains="social",
    )
    working = state.load_state()
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    client.com.atproto.repo.get_record.return_value = SimpleNamespace(
        uri=intent["uri"], cid="follow-cid", value=intent["record"]
    )

    assert follow_records.follow_account(client, working, did, "discovery")

    latest = state.load_state()
    assert not latest["follow_tracking"]["pending_follows"]
    assert state.get_follow_grace_dids(latest, cutoff_ts=0) == {did}
    client.app.bsky.graph.follow.create.assert_not_called()


def test_uncertain_follow_write_preserves_intent_and_original_error(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    missing = BadRequestError(Response(False, 400, {"error": "RecordNotFound"}, {}))
    client.com.atproto.repo.get_record.side_effect = [
        missing,
        requests.Timeout("read lost"),
    ]
    client.app.bsky.graph.follow.create.side_effect = requests.Timeout("write lost")

    with pytest.raises(requests.Timeout, match="write lost"):
        follow_records.follow_account(
            client, state.load_state(), "did:plc:subject", "followback"
        )

    assert set(state.load_state()["follow_tracking"]["pending_follows"]) == {
        "did:plc:subject"
    }
    client.app.bsky.graph.follow.create.assert_called_once()


def test_missing_record_after_failed_follow_write_does_not_retry(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    missing = BadRequestError(Response(False, 400, {"error": "RecordNotFound"}, {}))
    client.com.atproto.repo.get_record.side_effect = [missing, missing]
    client.app.bsky.graph.follow.create.side_effect = requests.Timeout("write lost")

    with pytest.raises(requests.Timeout, match="write lost"):
        follow_records.follow_account(
            client, state.load_state(), "did:plc:subject", "followback"
        )

    assert set(state.load_state()["follow_tracking"]["pending_follows"]) == {
        "did:plc:subject"
    }
    client.app.bsky.graph.follow.create.assert_called_once()


def test_reconciliation_keeps_pending_intent_when_record_is_absent(social_file):
    did = "did:plc:subject"
    intent = follow_records._build_intent("did:plc:bot", did, "followback")
    state.update_state(
        lambda latest: latest["follow_tracking"]["pending_follows"].update(
            {did: intent}
        ),
        domains="social",
    )
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    client.com.atproto.repo.get_record.side_effect = BadRequestError(
        Response(False, 400, {"error": "RecordNotFound"}, {})
    )

    follow_records.reconcile_pending_follows(client, state.load_state())

    assert set(state.load_state()["follow_tracking"]["pending_follows"]) == {did}
    client.app.bsky.graph.follow.create.assert_not_called()


def test_accepted_follow_timeout_does_not_create_twice(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    accepted = {}
    created_rkeys = []

    def get_record(params):
        record = accepted.get(params["rkey"])
        if record is None:
            raise BadRequestError(Response(False, 400, {"error": "RecordNotFound"}, {}))
        return record

    def create_record(*, repo, record, rkey):
        created_rkeys.append(rkey)
        accepted[rkey] = SimpleNamespace(
            uri=f"at://{repo}/app.bsky.graph.follow/{rkey}",
            cid="follow-cid",
            value=record.model_dump(by_alias=True, exclude_none=True),
        )
        raise requests.Timeout("response lost after acceptance")

    client.com.atproto.repo.get_record.side_effect = get_record
    client.app.bsky.graph.follow.create.side_effect = create_record
    working_state = state._default_state()
    followed = follow_interactors._follow_did_list(
        client,
        working_state,
        ["did:plc:subject"],
        dry_run=False,
        action_delay_seconds=0,
    )

    assert followed == 1
    assert len(created_rkeys) == 1
    assert not working_state["follow_tracking"]["pending_follows"]
    assert state.get_follow_grace_dids(working_state, cutoff_ts=0) == {
        "did:plc:subject"
    }


def test_state_less_follow_persists_intent_and_recovers_lost_response(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    records = {}
    create_calls = []

    def get_record(params):
        response = records.get(params["rkey"])
        if response is None:
            raise BadRequestError(Response(False, 400, {"error": "RecordNotFound"}, {}))
        return response

    def create_record(*, repo, record, rkey):
        create_calls.append(rkey)
        records[rkey] = SimpleNamespace(
            uri=f"at://{repo}/app.bsky.graph.follow/{rkey}",
            cid="follow-cid",
            value=record.model_dump(by_alias=True, exclude_none=True),
        )
        raise requests.Timeout("response lost after acceptance")

    client.com.atproto.repo.get_record.side_effect = get_record
    client.app.bsky.graph.follow.create.side_effect = create_record

    assert follow_records.follow_account(client, None, "did:plc:subject", "followback")

    persisted = state.load_state()
    assert len(create_calls) == 1
    assert not persisted["follow_tracking"]["pending_follows"]
    assert len(state.get_acquisition_cohorts(persisted)["members"]) == 1


def test_starter_pack_follow_does_not_create_acquisition_cohort(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    client.com.atproto.repo.get_record.side_effect = BadRequestError(
        Response(False, 400, {"error": "RecordNotFound"}, {})
    )
    client.app.bsky.graph.follow.create.return_value = SimpleNamespace(
        uri=f"at://did:plc:bot/app.bsky.graph.follow/{follow_records._follow_rkey('did:plc:subject')}",
        cid="follow-cid",
    )

    follow_records.follow_account(
        client, state.load_state(), "did:plc:subject", "starter_pack"
    )

    latest = state.load_state()
    assert not state.get_acquisition_cohorts(latest)["members"]
    assert not state.get_follow_grace_dids(latest, cutoff_ts=0)


def test_follow_record_recovers_a_lost_local_checkpoint(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    records = {}
    create_calls = []

    def get_record(params):
        response = records.get(params["rkey"])
        if response is None:
            raise BadRequestError(Response(False, 400, {"error": "RecordNotFound"}, {}))
        return response

    def create_record(*, repo, record, rkey):
        create_calls.append(rkey)
        response = SimpleNamespace(
            uri=f"at://{repo}/app.bsky.graph.follow/{rkey}",
            cid="follow-cid",
            value=record.model_dump(by_alias=True, exclude_none=True),
        )
        records[rkey] = response
        return response

    client.com.atproto.repo.get_record.side_effect = get_record
    client.app.bsky.graph.follow.create.side_effect = create_record
    working_state = state.load_state()

    with mock.patch.object(
        follow_records.state_transactions,
        "apply",
        side_effect=state_transactions.CheckpointError("checkpoint unavailable"),
    ):
        with pytest.raises(state_transactions.CheckpointError):
            follow_records.follow_account(
                client, working_state, "did:plc:subject", "discovery"
            )

    persisted = state.load_state()
    assert set(persisted["follow_tracking"]["pending_follows"]) == {"did:plc:subject"}
    follow_records.reconcile_pending_follows(client, persisted)

    recovered = state.load_state()
    assert not recovered["follow_tracking"]["pending_follows"]
    assert len(state.get_acquisition_cohorts(recovered)["members"]) == 1
    assert state.get_follow_grace_dids(recovered, cutoff_ts=0) == {"did:plc:subject"}
    assert len(create_calls) == 1


def test_follow_record_mismatch_does_not_clear_pending_intent(social_file):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    client.com.atproto.repo.get_record.return_value = SimpleNamespace(
        uri="at://did:plc:bot/app.bsky.graph.follow/follow-wrong",
        cid="other-cid",
        value={
            "$type": "app.bsky.graph.follow",
            "createdAt": "2026-11-09T00:00:00Z",
            "subject": "did:plc:other",
        },
    )
    working_state = state.load_state()

    with pytest.raises(ValueError, match="does not match"):
        follow_records.follow_account(
            client, working_state, "did:plc:subject", "interaction"
        )

    persisted = state.load_state()
    assert set(persisted["follow_tracking"]["pending_follows"]) == {"did:plc:subject"}
    assert not state.get_acquisition_cohorts(persisted)["members"]
    client.app.bsky.graph.follow.create.assert_not_called()


def test_attribution_scan_refuses_to_replace_concurrent_scan(social_file, monkeypatch):
    stale = state.load_state()

    def collect(*args):
        state.update_state(
            lambda latest: state.get_starter_pack_attribution(latest).update(
                last_checked_at="newer"
            ),
            domains="social",
        )
        return {"observations": []}

    monkeypatch.setattr(starter_pack_attribution, "_collect_attribution", collect)
    with pytest.raises(RuntimeError, match="changed during scan"):
        starter_pack_attribution.track_starter_pack_follows(mock.Mock(), stale, False)
    assert (
        state.get_starter_pack_attribution(state.load_state())["last_checked_at"]
        == "newer"
    )


def test_dry_run_likes_never_write_state(social_file):
    before = social_file.read_bytes()
    client = mock.Mock()
    client.app.bsky.notification.list_notifications.return_value = SimpleNamespace(
        notifications=[{"reason": "reply", "uri": "candidate", "cid": "cid"}],
        cursor=None,
    )
    assert interaction_likes.like_replies(client, state.load_state(), True, 0) == 1
    assert social_file.read_bytes() == before
    client.like.assert_not_called()


def test_completed_attribution_scan_preserves_other_social_fields(
    social_file, monkeypatch
):
    stale = state.load_state()
    state.update_state(
        lambda latest: state.record_liked_reply_uri(latest, "other-like"),
        domains="social",
    )
    scan = {
        "coverage_started_at": "2026-10-27T00:00:00Z",
        "checked_at": "2026-10-27T12:00:00Z",
        "high_water_indexed_at": "2026-10-27T11:00:00Z",
        "boundary_notification_hashes": {"hash"},
        "observations": [{"pack_uri": "at://pack", "date": "2026-10-27"}],
        "cutoff_date": "2026-09-20",
    }
    monkeypatch.setattr(
        starter_pack_attribution, "_collect_attribution", lambda *args: scan
    )
    assert (
        starter_pack_attribution.track_starter_pack_follows(mock.Mock(), stale, False)
        == 1
    )
    latest = state.load_state()
    assert state.get_starter_pack_attribution(latest)["packs"]["at://pack"][
        "daily_counts"
    ] == {"2026-10-27": 1}
    assert state.get_liked_reply_uris(latest) == {"other-like"}


def test_posting_stops_before_actions_if_required_checkpoint_is_missing_or_invalid(
    social_file, monkeypatch
):
    from thejokebot.commands import post_joke

    checkpoint = social_file.with_name("posting_state.json")
    login = mock.Mock()
    monkeypatch.setattr(post_joke, "login_client", login)

    checkpoint.unlink()
    with pytest.raises(state.StateReadError, match="posting"):
        post_joke.main()
    checkpoint.write_text("{}", encoding="utf-8")
    with pytest.raises(state.StateReadError, match="posted_jokes|provider"):
        post_joke.main()

    login.assert_not_called()


def test_follow_back_honours_manual_exclusion_after_history_cleanup(
    social_file, monkeypatch
):
    snapshot = state.load_state()
    excluded_did = "did:plc:excluded"
    former_did = "did:plc:former"
    state.record_unfollow(snapshot, excluded_did, "manual_block")
    state.record_unfollow(snapshot, excluded_did)
    state.record_unfollow(snapshot, former_did)
    state.prune_unfollow_history(snapshot, max_entries=2)

    client = mock.Mock()
    client.me.did = "did:plc:bot"
    fetch = mock.Mock(
        side_effect=[
            [SimpleNamespace(did=did) for did in (excluded_did, former_did)],
            [],
        ]
    )
    monkeypatch.setattr(follow_back, "fetch_paginated_data", fetch)
    summary = {}
    follow_back.follow_back(client, True, 0, summary, snapshot)

    assert state.get_manually_excluded_dids(snapshot) == {excluded_did}
    assert summary["follow_back_added"] == 1

    state.prune_unfollow_history(snapshot, max_entries=1)
    assert state.get_unfollowed_dids(snapshot) == {excluded_did}


@pytest.mark.parametrize("repeat_cursor", [True, False])
def test_interaction_scan_rejects_incomplete_pagination(monkeypatch, repeat_cursor):
    client = mock.Mock()
    notifications = {"notifications": [], "cursor": "first"}
    last_page = {**notifications, "cursor": "first" if repeat_cursor else "second"}
    monkeypatch.setattr(follow_interactors, "_MAX_PAGES", 2)
    monkeypatch.setattr(
        follow_interactors,
        "retry_network_call",
        mock.Mock(side_effect=[notifications, last_page]),
    )

    with pytest.raises(follow_interactors.IncompletePaginationError):
        follow_interactors._collect_interactor_dids(client, "did:plc:bot", 0)


def test_required_checkpoints_reject_invalid_objects_and_missing_receipts(social_file):
    health_file = social_file.with_name("provider_health_state.json")
    health_file.write_text("[]", encoding="utf-8")
    with pytest.raises(state.StateReadError, match="must be a JSON object"):
        state.load_state(required="provider_health")
    health_file.write_text("{}", encoding="utf-8")
    with pytest.raises(state.StateReadError, match="requires a health_checks object"):
        state.load_state(required="provider_health")

    moderation_file = social_file.with_name("moderation_state.json")
    moderation_file.write_text('{"reports": {}}', encoding="utf-8")
    with pytest.raises(
        state.StateReadError, match="reports.processed_notification_uris"
    ):
        state.load_state(required="moderation")


def test_social_login_failure_is_a_workflow_error(monkeypatch):
    from thejokebot.commands import follows_and_likes

    checkpoint = mock.Mock()
    monkeypatch.setattr(follows_and_likes.bot_state, "load_state", checkpoint)
    monkeypatch.setattr(
        follows_and_likes,
        "login_client",
        mock.Mock(side_effect=TimeoutError("offline")),
    )
    with pytest.raises(TimeoutError, match="offline"):
        follows_and_likes.main()
    checkpoint.assert_not_called()


def test_stale_follow_lists_use_verified_records_across_runs(social_file, monkeypatch):
    client = mock.Mock()
    client.me.did = "did:plc:bot"
    followers = [SimpleNamespace(did=f"did:plc:{name}") for name in ("one", "two")]
    records = {}

    def read(params):
        if params["rkey"] not in records:
            raise _api_error(400, "RecordNotFound")
        return records[params["rkey"]]

    def create(*, repo, rkey, record):
        records[rkey] = SimpleNamespace(
            uri=f"at://{repo}/app.bsky.graph.follow/{rkey}",
            cid="follow-cid",
            value=record.model_dump(by_alias=True, exclude_none=True),
        )
        return records[rkey]

    client.com.atproto.repo.get_record.side_effect = read
    client.app.bsky.graph.follow.create.side_effect = create
    fetch = mock.Mock(
        side_effect=lambda method, **kw: (
            followers if method is client.get_followers else []
        )
    )
    monkeypatch.setattr(follow_back, "fetch_paginated_data", fetch)
    monkeypatch.setattr(follow_back.time, "sleep", mock.Mock())
    expected = {f.did for f in followers}
    summary = {}
    assert follow_back.follow_back(client, False, 0, summary) == expected
    assert fetch.call_count == 4
    assert summary == {"follow_back_candidates": 2, "follow_back_added": 2, "failed": 0}
    assert follow_back.follow_back(client, False, 0, summary) == expected
    assert fetch.call_count == 6
    assert summary == {"follow_back_candidates": 0, "follow_back_added": 0, "failed": 0}
    assert client.app.bsky.graph.follow.create.call_count == 2
    assert client.com.atproto.repo.get_record.call_count == 6
    assert not state.load_state()["follow_tracking"]["pending_follows"]

    # A previous receipt must not suppress a legitimate re-follow after deletion.
    records.pop(next(iter(records)))
    assert follow_back.follow_back(client, False, 0, summary) == expected
    assert summary["follow_back_added"] == 1
    assert client.app.bsky.graph.follow.create.call_count == 3


@pytest.mark.parametrize("problem", ["timestamp", "subject", "timeout"])
def test_unverifiable_follow_keeps_social_work_and_failure_signal(
    social_file, monkeypatch, capsys, problem
):
    from thejokebot.commands import follows_and_likes as social

    client = mock.Mock()
    client.me.did = "did:plc:bot"
    did = "did:plc:subject"
    client.com.atproto.repo.get_record.side_effect = _api_error(400, "RecordNotFound")
    create = client.app.bsky.graph.follow.create
    create.return_value = SimpleNamespace(
        uri=f"at://{client.me.did}/app.bsky.graph.follow/{follow_records._follow_rkey(did)}",
        cid="cid",
    )
    follow_records.follow_account(client, None, did, "followback")
    read = client.com.atproto.repo.get_record
    read.side_effect = requests.Timeout() if problem == "timeout" else None
    value = create.call_args.kwargs["record"].model_dump(
        by_alias=True, exclude_none=True
    )
    if problem == "timestamp":
        value["createdAt"] = "2020-01-01T00:00:00Z"
    elif problem == "subject":
        value["subject"] = "did:plc:other"
    read.return_value = SimpleNamespace(
        uri=create.return_value.uri, cid="cid", value=value
    )
    existing = "did:plc:existing"
    monkeypatch.setattr(
        follow_back,
        "fetch_paginated_data",
        mock.Mock(
            side_effect=[[SimpleNamespace(did=did)], [SimpleNamespace(did=existing)]]
        ),
    )
    monkeypatch.setattr(
        social,
        "get_runtime_controls",
        lambda: {"dry_run": False, "action_delay_seconds": 0},
    )
    monkeypatch.setattr(social, "login_client", lambda: (client, "bot.test"))
    monkeypatch.setattr(
        blocks, "reconcile_configured_blocks", mock.Mock(return_value=0)
    )
    monkeypatch.setattr(
        starter_pack_attribution,
        "track_starter_pack_follows",
        mock.Mock(return_value=0),
    )
    interactors = mock.Mock(return_value=0)
    creators = mock.Mock()
    monkeypatch.setattr(follow_interactors, "follow_interactors", interactors)
    monkeypatch.setattr(follow_interactors, "follow_content_creators", creators)
    reply = mock.Mock(return_value=1)
    like = mock.Mock(return_value=1)
    monkeypatch.setattr(joke_requests, "reply_to_joke_requests", reply)
    monkeypatch.setattr(interaction_likes, "like_replies", like)

    with pytest.raises(RuntimeError, match="1 failed action"):
        social.main()
    reply.assert_called_once()
    like.assert_called_once()
    for phase in (interactors, creators):
        assert phase.call_args.kwargs["following_dids"] == {did, existing}
    client.app.bsky.graph.follow.create.assert_called_once()
    output = capsys.readouterr().out
    assert "Social summary:" in output and "failed=1" in output
    assert did not in output


@pytest.mark.parametrize(
    "created", [None, "invalid", "2026-01-01T00:00:00", "2026-01-03T00:00:00Z"]
)
def test_unreliable_follow_time_keeps_observation_and_allows_next_event(created):
    observed = datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp()
    page = {"seen_hashes": set(), "incoming": []}
    for key, raw in (("first", created), ("second", "2026-01-01T23:00:00Z")):
        notification = {
            "reason": "follow",
            "author": {"did": f"did:plc:{key}"},
            "record": {"created_at": raw},
        }
        starter_pack_attribution._record_observation(
            notification, observed, key, observed - 1, set(), page
        )
    first, second = page["incoming"]
    assert first["created"] is None
    assert first["date"] == "2026-01-02"
    assert (
        starter_pack_attribution._follow_order(
            first, {}, (observed, {first["did"]}), {}
        )
        == "unknown"
    )
    assert second["created"] == observed - 3600
    assert second["date"] == "2026-01-01"
