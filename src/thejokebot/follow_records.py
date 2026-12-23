"""Create and reconcile follow records without duplicating ambiguous writes."""

import copy
import hashlib
from datetime import datetime, timezone

from atproto import models
from atproto_client.exceptions import BadRequestError

from thejokebot import state as bot_state
from thejokebot import activity, state_transactions
from thejokebot.runtime import get_nested_value, retry_network_call

_COLLECTION = "app.bsky.graph.follow"
_TID_ALPHABET = "234567abcdefghijklmnopqrstuvwxyz"
_GRACE_SOURCES = {"interaction": "interaction", "discovery": "follow_fellows"}
_FOLLOW_SOURCES = {"followback", *_GRACE_SOURCES, "starter_pack"}


def _follow_rkey(did: str) -> str:
    digest = hashlib.sha256(did.encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)
    encoded = ["2"] * 13
    for index in range(12, -1, -1):
        value, digit = divmod(value, len(_TID_ALPHABET))
        encoded[index] = _TID_ALPHABET[digit]
    return "".join(encoded)


def _build_intent(
    repo_did: str, did: str, source: str, *, created_at: datetime | None = None
) -> dict:
    created_at = created_at or datetime.now(timezone.utc)
    record = models.AppBskyGraphFollow.Record(
        subject=did,
        created_at=created_at.isoformat().replace("+00:00", "Z"),
    ).model_dump(by_alias=True, exclude_none=True)
    rkey = _follow_rkey(did)
    return {
        "rkey": rkey,
        "uri": f"at://{repo_did}/{_COLLECTION}/{rkey}",
        "record": record,
        "source": source,
    }


def _prepare_intent(latest: dict, repo_did: str, did: str, source: str) -> dict:
    pending = latest.setdefault("follow_tracking", {}).setdefault("pending_follows", {})
    existing = pending.get(did)
    if existing is not None:
        if (
            not isinstance(existing, dict)
            or not isinstance(existing.get("record"), dict)
            or existing.get("source") not in _FOLLOW_SOURCES
            or existing.get("rkey") != _follow_rkey(did)
            or existing.get("uri")
            != f"at://{repo_did}/{_COLLECTION}/{existing.get('rkey')}"
            or existing["record"].get("subject") != did
            or existing["record"].get("$type") != _COLLECTION
        ):
            raise ValueError("Invalid pending follow intent")
        return copy.deepcopy(existing)

    intent = _build_intent(repo_did, did, source)
    pending[did] = intent
    return intent


def _record_at_key(client, repo_did: str, intent: dict):
    try:
        return retry_network_call(
            lambda: client.com.atproto.repo.get_record(
                {
                    "repo": repo_did,
                    "collection": _COLLECTION,
                    "rkey": intent["rkey"],
                }
            ),
            description="reconciling follow record",
        )
    except BadRequestError as exc:
        if (
            get_nested_value(exc, "response", "status_code") == 400
            and get_nested_value(exc, "response", "content", "error")
            == "RecordNotFound"
        ):
            return None
        raise


def _normalise_follow_record(value) -> dict:
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        value = model_dump(by_alias=True, exclude_none=True)
    if not isinstance(value, dict):
        raise ValueError("Follow record receipt has an unexpected value")
    try:
        return models.AppBskyGraphFollow.Record.model_validate(value).model_dump(
            by_alias=True, exclude_none=True
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Follow record receipt is malformed") from exc


def _verify_record_response(response, intent: dict) -> None:
    uri = get_nested_value(response, "uri")
    cid = get_nested_value(response, "cid")
    if uri != intent["uri"] or not isinstance(cid, str) or not cid:
        raise ValueError("Follow record receipt does not match its saved intent")
    value = get_nested_value(response, "value")
    if value is not None and _normalise_follow_record(value) != intent["record"]:
        raise ValueError("Follow record receipt does not match its saved intent")


def _verify_existing_record(response, intent: dict) -> None:
    _verify_record_response(response, intent)
    if get_nested_value(response, "value") is None:
        raise ValueError("Existing follow record receipt has no value")


def verify_follow_receipt(client, state: dict, did: str) -> bool:
    """Check a saved receipt against the current record when the graph omits it."""
    receipts = state.get("follow_tracking", {}).get("recent_follow_receipts", {})
    timestamp = receipts.get(hashlib.sha256(did.encode()).hexdigest())
    if timestamp is None:
        return False

    repo = client.me.did
    intent = _build_intent(
        repo,
        did,
        "followback",
        created_at=datetime.fromtimestamp(timestamp, timezone.utc),
    )
    existing = _record_at_key(client, repo, intent)
    if existing is None:
        return False
    _verify_existing_record(existing, intent)
    return True


def _checkpoint_follow(state: dict, did: str, intent: dict) -> None:
    def apply(latest: dict) -> None:
        pending = latest.setdefault("follow_tracking", {}).setdefault(
            "pending_follows", {}
        )
        current = pending.get(did)
        if current is None:
            return
        if current != intent:
            raise ValueError("Pending follow intent changed during reconciliation")
        del pending[did]
        created_at = datetime.fromisoformat(
            intent["record"]["createdAt"].replace("Z", "+00:00")
        )
        recent_follows = latest["follow_tracking"].setdefault(
            "recent_follow_receipts", {}
        )
        recent_follows[hashlib.sha256(did.encode()).hexdigest()] = (
            created_at.timestamp()
        )
        if intent["source"] in bot_state.ACQUISITION_COHORT_SOURCES:
            bot_state.record_acquisition(latest, did, intent["source"])
        grace_source = _GRACE_SOURCES.get(intent["source"])
        if grace_source is not None:
            bot_state.record_follow_grace(latest, did, source=grace_source)
            bot_state.prune_follow_grace(latest)

    state_transactions.apply(state, apply, domains="social")


def follow_account(client, state: dict | None, did: str, source: str) -> bool:
    """Follow once, retaining a verifiable intent across ambiguous outcomes."""
    repo_did = client.me.did
    if source not in _FOLLOW_SOURCES:
        raise ValueError(f"Unknown follow source: {source}")

    if state is None:
        state = bot_state.load_state(required="social")
    intent = bot_state.update_state(
        lambda latest: _prepare_intent(latest, repo_did, did, source),
        domains="social",
    )
    state.setdefault("follow_tracking", {}).setdefault("pending_follows", {})[did] = (
        copy.deepcopy(intent)
    )

    existing = _record_at_key(client, repo_did, intent)
    if existing is not None:
        _verify_existing_record(existing, intent)
        _checkpoint_follow(state, did, intent)
        return True

    record = models.AppBskyGraphFollow.Record.model_validate(intent["record"])
    try:
        response = client.app.bsky.graph.follow.create(
            repo=repo_did,
            record=record,
            rkey=intent["rkey"],
        )
    except Exception as create_error:
        try:
            existing = _record_at_key(client, repo_did, intent)
        except Exception:
            raise create_error
        if existing is None:
            raise
        _verify_existing_record(existing, intent)
    else:
        response = {
            "uri": get_nested_value(response, "uri"),
            "cid": get_nested_value(response, "cid"),
            "value": intent["record"],
        }
        _verify_record_response(response, intent)

    _checkpoint_follow(state, did, intent)
    return True


def reconcile_pending_follows(client, state: dict) -> None:
    """Confirm accepted follow writes whose local checkpoint did not complete."""
    if activity.enabled():
        reconcile_unfollows(client, state)
    latest = bot_state.load_state(required="social")
    pending = copy.deepcopy(
        latest.get("follow_tracking", {}).get("pending_follows", {})
    )
    state.setdefault("follow_tracking", {})["pending_follows"] = copy.deepcopy(pending)
    absent = {}
    for did, intent in pending.items():
        existing = _record_at_key(client, client.me.did, intent)
        if existing is None:
            if intent.get("reserved"):
                absent[did] = intent
            continue
        _verify_existing_record(existing, intent)
        _checkpoint_follow(state, did, intent)
    if absent:
        # A dead runner can leave an entire unsent batch behind. Reconsider
        # eligibility on a future scan instead of retrying obsolete candidates.
        def discard(latest):
            current = latest["follow_tracking"]["pending_follows"]
            for did, expected in absent.items():
                if current.get(did) == expected:
                    del current[did]

        state_transactions.apply(state, discard, domains="social")


def reserve_batch(client, dids, source, dry_run):
    """Commit deterministic record intents before sending any of the batch."""
    if dry_run or not activity.enabled() or not dids:
        return len(dids)
    count = activity.take("follow", len(dids))
    if count:

        def prepare(latest):
            for did in dids[:count]:
                intent = _prepare_intent(latest, client.me.did, did, source)
                intent["reserved"] = True

        bot_state.update_state(prepare, domains="social")
        # Creator follows may follow a checkpointed joke reply.
        activity.checkpoint("posting", "social")
    return count


def reconcile_unfollows(client, working):
    """An interrupted deletion is confirmed only by absence at its original key."""
    pending = working["unfollow_history"].get("pending", {})
    if not pending:
        return
    repo = client.me.did
    prefix = f"at://{repo}/{_COLLECTION}/"
    deleted = []
    for did, uri in pending.items():
        if not uri.startswith(prefix):
            raise ValueError("Unexpected pending unfollow account")
        record = _record_at_key(client, repo, {"rkey": uri.removeprefix(prefix)})
        if record is None:
            deleted.append(did)
        elif (
            get_nested_value(record, "uri") != uri
            or get_nested_value(record, "value", "subject") != did
        ):
            raise ValueError("Pending unfollow record mismatch")

    def confirm(latest):
        if latest["unfollow_history"].get("pending") != pending:
            raise ValueError("Pending unfollows changed during reconciliation")
        for did in deleted:
            bot_state.record_unfollow(latest, did)
        latest["unfollow_history"].pop("pending")
        bot_state.prune_unfollow_history(latest)

    state_transactions.apply(working, confirm, domains="social")
