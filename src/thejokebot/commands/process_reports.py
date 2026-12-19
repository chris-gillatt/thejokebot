"""Process Bluesky #report replies and emit denylist PR proposals."""

import base64
import json
import os
import re
from pathlib import Path

import requests
import atproto_client.exceptions

from thejokebot import activity
from thejokebot import config as runtime_config
from thejokebot import denylist as joke_denylist
from thejokebot import state as bot_state
from thejokebot import report_transactions, state_transactions
from atproto import models
from thejokebot.runtime import (
    get_int_env,
    get_nested_value,
    login_client,
    mask_sensitive,
    retry_network_call,
    get_runtime_controls,
)
from thejokebot.paths import AGENT_TMP_DIR

REPORT_TAG_PATTERN = re.compile(r"(?:^|\s)#report\b", re.IGNORECASE)
TRAILING_TAGS_PATTERN = re.compile(r"\n\n(?:#\w+\s*)+$", re.IGNORECASE)
DEFAULT_OUTPUT_PATH = AGENT_TMP_DIR / "report_proposals.json"
_REPORTS_CONFIG = runtime_config.get_reports_config()
DEFAULT_MAX_PAGES = _REPORTS_CONFIG["max_pages"]
DEFAULT_PAGE_LIMIT = _REPORTS_CONFIG["page_limit"]
DEFAULT_MAX_UNRESOLVED_ATTEMPTS = 3


def _moderation_summary_line(
    proposals: int,
    acknowledgements: int,
    approved_removals: int,
    unresolved: int,
) -> str:
    return (
        f"Moderation summary: proposals={proposals}, "
        f"acknowledgements={acknowledgements}, "
        f"approved_removals={approved_removals}, unresolved={unresolved}."
    )


_ACK_TEXT = "Eek! Thanks for flagging that \U0001f648 I'll get it sent for review!"


def _exc_name(exc: Exception) -> str:
    return type(exc).__name__


def _normalise_text(record) -> str:
    text = get_nested_value(record, "text")
    if isinstance(text, str):
        return text
    return ""


def has_report_tag(text: str) -> bool:
    """Return True when text contains #report as a standalone hashtag."""
    return bool(REPORT_TAG_PATTERN.search(text or ""))


def _extract_parent_uri(notification) -> str | None:
    reason_subject = get_nested_value(notification, "reason_subject")
    if not reason_subject:
        reason_subject = get_nested_value(notification, "reasonSubject")
    if reason_subject:
        return reason_subject

    record = get_nested_value(notification, "record")
    return get_nested_value(record, "reply", "parent", "uri")


def _extract_notification(notification) -> dict:
    """
    Extract report-relevant fields from a notification payload.

    Supports both dict-like and model-like responses from atproto objects and
    normalises naming variants (snake_case vs camelCase) used by different
    response wrappers.
    """
    record = get_nested_value(notification, "record")
    return {
        "reason": get_nested_value(notification, "reason"),
        "notification_uri": get_nested_value(notification, "uri"),
        "author_did": get_nested_value(notification, "author", "did") or "unknown",
        "reply_uri": get_nested_value(notification, "uri"),
        "reply_cid": get_nested_value(notification, "cid"),
        "reply_text": _normalise_text(record),
        "source_post_uri": _extract_parent_uri(notification),
        "root_uri": get_nested_value(notification, "record", "reply", "root", "uri"),
        "root_cid": get_nested_value(notification, "record", "reply", "root", "cid"),
        "indexed_at": get_nested_value(notification, "indexed_at")
        or get_nested_value(notification, "indexedAt"),
    }


def _decode_joke_preview(b64_text: str, max_chars: int = 180) -> str:
    try:
        decoded = base64.b64decode(b64_text).decode("utf-8", errors="replace")
    except Exception:
        return "<unable to decode joke text>"
    if len(decoded) <= max_chars:
        return decoded
    return decoded[: max_chars - 3] + "..."


def _extract_thread_post_text(client, post_uri: str) -> str | None:
    """Fetch the replied-to post text for fallback joke mapping."""
    try:
        response = client.get_post_thread(uri=post_uri, depth=0)
    except Exception:
        return None

    thread = get_nested_value(response, "thread")
    post = get_nested_value(thread, "post")
    record = get_nested_value(post, "record")
    text = _normalise_text(record)
    if not text:
        return None

    # Posted jokes append hashtags on a new paragraph. Strip trailing hashtags
    # so encoded text matches the stored joke body.
    text = TRAILING_TAGS_PATTERN.sub("", text).strip()
    return text or None


def _encode_text_b64(text: str | None) -> str | None:
    if not text:
        return None
    return base64.b64encode(text.encode("utf-8")).decode("utf-8")


def _delete_post(client, post_uri: str) -> tuple[bool, bool]:
    """
    Delete a single Bluesky post by AT URI.

    Returns (success, should_retry):
    - (True, False): Post deleted successfully
    - (False, True): Transient error (network/timeout); will retry on next run
    - (False, False): Permanent error (invalid URI/format); will not retry
    """
    masked_post_uri = mask_sensitive(post_uri)
    try:
        parts = post_uri.split("/")
        if len(parts) < 4:
            print(f"Warning: invalid post URI format, skipping: {masked_post_uri}")
            return False, False
        repo = parts[2]
        rkey = parts[-1]
        retry_network_call(
            lambda: client.app.bsky.feed.post.delete(repo=repo, rkey=rkey),
            description=f"deleting post {masked_post_uri}",
        )
        return True, False
    except (
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
    ) as exc:
        print(
            f"Warning: transient error deleting post {masked_post_uri}, will retry: {_exc_name(exc)}"
        )
        return False, True
    except (
        ValueError,
        AttributeError,
        atproto_client.exceptions.BadRequestError,
    ) as exc:
        print(
            f"Warning: permanent error deleting post {masked_post_uri}, skipping: {_exc_name(exc)}"
        )
        return False, False


def _has_acknowledgement(client, reply_uri):
    response = retry_network_call(
        lambda: client.get_post_thread(uri=reply_uri, depth=1),
        description="verifying report acknowledgement thread",
    )
    thread = get_nested_value(response, "thread")
    bot_did = get_nested_value(client, "me", "did")
    if get_nested_value(thread, "post", "uri") != reply_uri or not isinstance(
        bot_did, str
    ):
        return None
    return any(
        get_nested_value(reply, "post", "author", "did") == bot_did
        and get_nested_value(reply, "post", "record", "text") == _ACK_TEXT
        for reply in get_nested_value(thread, "replies") or []
    )


def acknowledge_report(client, proposal: dict) -> tuple[bool, bool]:
    """
    Reply to a #report notification to acknowledge receipt to the reporter.

    Returns (success, should_retry):
    - (True, False): Acknowledgement sent successfully
    - (False, True): Transient error (network/timeout); will retry on next run
    - (False, False): Permanent error (missing fields/invalid refs); will not retry
    """
    reply_uri = proposal.get("source_reply_uri")
    reply_cid = proposal.get("reply_cid")
    root_uri = proposal.get("root_uri") or proposal.get("source_post_uri")
    root_cid = proposal.get("root_cid")

    if not reply_uri or not reply_cid or not root_uri or not root_cid:
        return False, False

    masked_reply_uri = mask_sensitive(reply_uri)

    try:
        existing_ack = _has_acknowledgement(client, reply_uri)
        if existing_ack is None:
            return False, True
        if existing_ack:
            return True, False
        reply_ref = models.AppBskyFeedPost.ReplyRef(
            parent=models.ComAtprotoRepoStrongRef.Main(uri=reply_uri, cid=reply_cid),
            root=models.ComAtprotoRepoStrongRef.Main(uri=root_uri, cid=root_cid),
        )
        retry_network_call(
            lambda: client.send_post(text=_ACK_TEXT, reply_to=reply_ref),
            description=f"acknowledging report {masked_reply_uri}",
            max_attempts=1,
        )
        return True, False
    except (
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
    ) as exc:
        print(
            f"Warning: transient error acknowledging {masked_reply_uri}, will retry: {_exc_name(exc)}"
        )
        return False, True
    except (
        ValueError,
        AttributeError,
        atproto_client.exceptions.BadRequestError,
    ) as exc:
        print(
            f"Warning: permanent error acknowledging {masked_reply_uri}, skipping: {_exc_name(exc)}"
        )
        return False, False


def delete_approved_report_posts(client, denylist: dict, state: dict) -> int:
    """Delete original joke posts whose denylist entries have been approved.

    Iterates over denylist entries that carry a source_post_uri. Any URI not
    yet recorded as deleted in state is attempted. Successfully deleted URIs
    are recorded so the attempt is not retried. Permanent errors are marked to
    avoid retry spam; transient errors are left unrecorded for next attempt.

    Returns the number of posts deleted in this run.
    """
    already_deleted = bot_state.get_deleted_post_uris(state)
    deleted_count = 0

    for entry in denylist.get("jokes", []):
        uri = entry.get("source_post_uri")
        if not uri or uri in already_deleted:
            continue
        success, should_retry = _delete_post(client, uri)
        masked_uri = mask_sensitive(uri)
        if success:
            report_transactions.receipt(state, uri, deleted=True)
            already_deleted.add(uri)
            deleted_count += 1
            print(f"Deleted approved report post: {masked_uri}")
        elif not should_retry:
            # Mark permanent failures to avoid retrying forever
            report_transactions.receipt(state, uri, deleted=True, successful=False)
            already_deleted.add(uri)
            print(f"Recorded permanent failure for: {masked_uri}")

    return deleted_count


def _resolve_notification_proposal(
    parsed, post_uri_index, denylisted_b64s, seen_b64s, client
):
    """Evaluate a single notification and return a ``(proposal_or_None, should_mark_processed)`` tuple.

    ``should_mark_processed=True`` means the caller should record the notification URI
    as processed so it is skipped on the next run.
    ``should_mark_processed=False`` means the notification should be retried (transient failure).
    """
    if parsed["reason"] != "reply":
        return None, True
    if not has_report_tag(parsed["reply_text"]):
        return None, True

    source_post_uri = parsed["source_post_uri"]
    if not source_post_uri:
        return None, True

    posted_entry = post_uri_index.get(source_post_uri)
    b64_value = posted_entry.get("b64") if posted_entry else None
    if not b64_value:
        fetched_text = _extract_thread_post_text(client, source_post_uri)
        b64_value = _encode_text_b64(fetched_text)

    if not b64_value:
        # Keep retriable — transient API failure may prevent b64 resolution.
        return None, False

    if b64_value in denylisted_b64s or b64_value in seen_b64s:
        return None, True

    proposal = {
        "b64": b64_value,
        "source_provider": posted_entry.get("provider") if posted_entry else "unknown",
        "source_post_uri": source_post_uri,
        "source_reply_uri": parsed["reply_uri"],
        "reply_cid": parsed["reply_cid"],
        "root_uri": parsed["root_uri"] or source_post_uri,
        "root_cid": parsed["root_cid"],
        "reporter_did": parsed["author_did"],
        "reply_text": parsed["reply_text"],
        "reply_indexed_at": parsed["indexed_at"],
        "joke_preview": _decode_joke_preview(b64_value),
        "reason": "user_reply_report",
    }
    return proposal, True


def _process_report_notification(
    notification,
    client,
    state,
    scan_context,
):
    parsed = _extract_notification(notification)
    notification_uri = parsed["notification_uri"]
    if not notification_uri:
        return None
    if notification_uri in scan_context["processed_uris"]:
        scan_context["changes"]["resolved"].add(notification_uri)
        bot_state.clear_unresolved_notification_attempt(state, notification_uri)
        return None

    proposal, should_mark = _resolve_notification_proposal(
        parsed,
        scan_context["post_uri_index"],
        scan_context["denylisted_b64s"],
        scan_context["seen_b64s"],
        client,
    )
    if should_mark:
        scan_context["changes"]["resolved"].add(notification_uri)
        scan_context["processed_notifications"].add(notification_uri)
        bot_state.clear_unresolved_notification_attempt(state, notification_uri)
        return proposal

    scan_context["changes"]["attempted"].append(notification_uri)
    unresolved_attempts = bot_state.increment_unresolved_notification_attempt(
        state, notification_uri
    )
    if unresolved_attempts < scan_context["max_unresolved_attempts"]:
        return proposal
    scan_context["processed_notifications"].add(notification_uri)
    bot_state.clear_unresolved_notification_attempt(state, notification_uri)
    masked_uri = mask_sensitive(notification_uri)
    print(
        "Warning: giving up on unresolved report notification "
        f"after {unresolved_attempts} attempt(s): {masked_uri}"
    )
    return proposal


def collect_report_proposals(
    client, state: dict, denylisted_b64s: set[str], changes: dict | None = None
) -> tuple[list[dict], set[str], int]:
    """
    Collect new denylist proposals from reply notifications.

    Workflow:
    1. Page through recent reply notifications with safety limits.
    2. Skip already-processed notifications for idempotency.
    3. Keep only replies containing #report.
    4. Resolve the source joke via state index or thread fetch fallback.
    5. Emit unique proposals not already denylisted.

    Returns:
    - proposals: new denylist proposal dicts
    - processed_notifications: URIs to persist as processed this run
    - pages_fetched: number of notification pages requested
    """
    processed_uris = bot_state.get_processed_notification_uris(state)
    post_uri_index = bot_state.get_post_uri_index(state)

    page_limit = get_int_env("BLUESKY_REPORT_PAGE_LIMIT", DEFAULT_PAGE_LIMIT, minimum=1)
    max_pages = get_int_env("BLUESKY_REPORT_MAX_PAGES", DEFAULT_MAX_PAGES, minimum=1)
    max_unresolved_attempts = get_int_env(
        "BLUESKY_REPORT_MAX_UNRESOLVED_ATTEMPTS",
        DEFAULT_MAX_UNRESOLVED_ATTEMPTS,
        minimum=1,
    )
    if changes is None:
        changes = {}
    changes.update(
        resolved=set(),
        attempted=[],
        max_attempts=max_unresolved_attempts,
        complete=False,
    )

    cursor = None
    proposals: list[dict] = []
    seen_b64s: set[str] = set()
    processed_notifications: set[str] = set()
    scan_context = {
        "processed_uris": processed_uris,
        "post_uri_index": post_uri_index,
        "denylisted_b64s": denylisted_b64s,
        "seen_b64s": seen_b64s,
        "processed_notifications": processed_notifications,
        "max_unresolved_attempts": max_unresolved_attempts,
        "changes": changes,
    }

    pages_fetched = 0
    for _ in range(max_pages):
        try:
            response = retry_network_call(
                lambda: client.app.bsky.notification.list_notifications(
                    params={
                        "cursor": cursor,
                        "limit": page_limit,
                        "reasons": ["reply"],
                    }
                ),
                description="listing report notifications",
            )
        except (
            requests.RequestException,
            TimeoutError,
            atproto_client.exceptions.NetworkError,
        ) as exc:
            print(
                "Warning: failed to list report notifications after retries: "
                f"{_exc_name(exc)}"
            )
            break
        pages_fetched += 1

        notifications = get_nested_value(response, "notifications") or []
        for notification in notifications:
            proposal = _process_report_notification(
                notification,
                client,
                state,
                scan_context,
            )
            if proposal is not None:
                proposals.append(proposal)
                seen_b64s.add(proposal["b64"])

        cursor = get_nested_value(response, "cursor")
        if not cursor:
            changes["complete"] = True
            break

    return proposals, processed_notifications, pages_fetched


def _write_output(output_path: Path, payload: dict) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_suffix(output_path.suffix + ".tmp")
    with open(temporary_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
        f.write("\n")
    os.replace(temporary_path, output_path)


def main() -> None:
    output_path = Path(os.getenv("BLUESKY_REPORT_OUTPUT", str(DEFAULT_OUTPUT_PATH)))

    state = bot_state.load_state(required=("posting", "moderation"))
    denylist = joke_denylist.load_denylist()
    denylisted_b64s = joke_denylist.get_denylisted_b64s(denylist)

    client, _ = login_client()
    dry_run = get_runtime_controls()["dry_run"]

    deleted_count = (
        0 if dry_run else delete_approved_report_posts(client, denylist, state)
    )

    changes = {}
    proposals, processed_notifications, pages_fetched = collect_report_proposals(
        client,
        state,
        denylisted_b64s,
        changes,
    )

    payload = {
        "source": "app.bsky.notification.listNotifications",
        "pages_fetched": pages_fetched,
        "proposal_count": len(proposals),
        "proposals": proposals,
    }
    _write_output(output_path, payload)
    if not dry_run:
        report_transactions.scan(state, processed_notifications, changes, proposals)

    acknowledged_uris = bot_state.get_acknowledged_report_uris(state)
    ack_count = 0
    pending = list(report_transactions.pending_acknowledgements(state).values())
    for proposal in pending if not dry_run else []:
        reply_uri = proposal.get("source_reply_uri")
        if reply_uri and reply_uri not in acknowledged_uris:
            if not activity.take("acknowledge"):
                break
            success, should_retry = acknowledge_report(client, proposal)
            masked_reply_uri = mask_sensitive(reply_uri)
            if success:
                report_transactions.receipt(state, reply_uri)
                acknowledged_uris.add(reply_uri)
                ack_count += 1
                print(f"Acknowledged report reply: {masked_reply_uri}")
            elif not should_retry:
                # Mark permanent failures to avoid retrying forever
                report_transactions.receipt(state, reply_uri)
                acknowledged_uris.add(reply_uri)
                print(f"Recorded permanent failure for: {masked_reply_uri}")

    unresolved_count = len(bot_state.get_unresolved_notification_attempts(state))
    if not dry_run:
        state_transactions.apply(
            state,
            lambda latest: bot_state.record_moderation_activity(
                latest,
                proposals=len(proposals),
                acknowledgements=ack_count,
                approved_removals=deleted_count,
                unresolved=len(bot_state.get_unresolved_notification_attempts(latest)),
            ),
            domains="moderation",
        )

    print(f"Processed notifications: {len(processed_notifications)}")
    print(f"New report proposals: {len(proposals)}")
    print(f"Report replies acknowledged: {ack_count}")
    print(f"Approved posts deleted: {deleted_count}")
    print(
        _moderation_summary_line(
            len(proposals), ack_count, deleted_count, unresolved_count
        )
    )
    print(f"Output written to {output_path}")


if __name__ == "__main__":
    main()
