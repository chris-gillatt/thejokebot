"""Recover scheduled posts whose runner stopped before saving a receipt."""

import base64
import hashlib
import secrets
import subprocess
import sys
import time
from datetime import datetime

from atproto import models
from atproto_client.exceptions import BadRequestError

from thejokebot import state
from thejokebot.runtime import get_nested_value

_COLLECTION = "app.bsky.feed.post"


def _record_key() -> str:
    """Encode a microsecond timestamp and ten clock bits as an AT Protocol TID."""
    value = ((time.time_ns() // 1000) << 10) | secrets.randbits(10)
    alphabet = "234567abcdefghijklmnopqrstuvwxyz"
    return "".join(alphabet[(value >> shift) & 31] for shift in range(60, -1, -5))


def _reserve(latest, intent):
    posting = latest["posting"]
    if "pending" in posting:
        raise ValueError("A pending post requires reconciliation")
    posting["pending"] = intent


def _verify(response, intent):
    if get_nested_value(response, "uri") != intent["uri"] or not get_nested_value(
        response, "cid"
    ):
        raise ValueError("Posting receipt does not match the reserved record")


def publish(client, run_id, text, facets, provider, starting_provider):
    key = _record_key()
    repo = client.me.did
    created = client.get_current_time_iso()
    record = models.AppBskyFeedPost.Record(
        created_at=created, text=text, facets=facets, langs=["en"]
    )
    intent = {
        "run_id": run_id,
        "uri": f"at://{repo}/{_COLLECTION}/{key}",
        "created_at": created,
        "digest": hashlib.sha256(text.encode()).hexdigest(),
        "provider": provider,
        "starting_provider": starting_provider,
    }
    state.update_state(lambda latest: _reserve(latest, intent), domains="posting")
    # A runner-local file cannot survive runner loss. Require a successful push.
    subprocess.run(  # NOSONAR -- fixed argument list, no shell.
        [
            sys.executable,
            "scripts/persist_workflow_state.py",
            "--commit-message",
            f"chore(posting): reserve record for run {run_id}",
            "state/posting_state.json",
        ],
        check=True,
    )
    response = client.app.bsky.feed.post.create(repo=repo, record=record, rkey=key)
    _verify(response, intent)
    return response


def complete(latest, uri):
    pending = latest["posting"].get("pending")
    if pending is not None:
        if pending["uri"] != uri:
            raise ValueError("Pending post changed before receipt")
        latest["posted_jokes"][-1]["run_id"] = pending["run_id"]
        del latest["posting"]["pending"]


def _recover(latest, intent, response, pool_size):
    if latest["posting"].get("pending") != intent:
        raise ValueError("Pending post changed during reconciliation")
    if response is None:
        del latest["posting"]["pending"]
        return
    _verify(response, intent)
    value = response.value
    if isinstance(value, dict):
        value = models.AppBskyFeedPost.Record.model_validate(value)
    if (
        value.created_at != intent["created_at"]
        or value.reply is not None
        or hashlib.sha256(value.text.encode()).hexdigest() != intent["digest"]
    ):
        raise ValueError("Bluesky post differs from the reserved record")
    body, tags = value.text.rsplit("\n\n", 1)
    state.add_posted_joke(
        latest,
        base64.b64encode(body.encode()).decode(),
        intent["provider"],
        response.uri,
        response.cid,
        tags.split(),
    )
    timestamp = int(datetime.fromisoformat(value.created_at).timestamp())
    latest["posted_jokes"][-1]["ts"] = timestamp
    state.advance_posting_tag_offset(latest, 1, pool_size)
    if intent["starting_provider"]:
        state.record_provider_started(latest, intent["starting_provider"])
        latest["provider"]["last_started_primary_at"] = timestamp
    if intent["provider"] != "fallback":
        state.record_provider_used(latest, intent["provider"])
        latest["provider"]["last_used_at"] = timestamp
    complete(latest, response.uri)


def reconcile(client, intent, pool_size):
    repo = client.me.did
    prefix = f"at://{repo}/{_COLLECTION}/"
    if not intent["uri"].startswith(prefix):
        raise ValueError("Pending post belongs to another account")
    try:
        response = client.com.atproto.repo.get_record(
            {
                "repo": repo,
                "collection": _COLLECTION,
                "rkey": intent["uri"].removeprefix(prefix),
            }
        )
        if response is None:
            raise ValueError("Missing Bluesky record response")
    except BadRequestError as error:
        if (
            get_nested_value(error, "response", "status_code") != 400
            or get_nested_value(error, "response", "content", "error")
            != "RecordNotFound"
        ):
            raise
        response = None
    state.update_state(
        lambda latest: _recover(latest, intent, response, pool_size), domains="posting"
    )
