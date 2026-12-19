import os
import time
import json
import re
import requests
import atproto_client.exceptions
from thejokebot import activity, follow_records
from thejokebot import config as runtime_config
from thejokebot import content_creators
from colorama import Fore, Style
from thejokebot.followers import (
    FULL_GRAPH_MAX_PAGES,
    FULL_GRAPH_MAX_RUNTIME_SECONDS,
    IncompletePaginationError,
    fetch_list_member_dids,
    fetch_paginated_data,
)
from thejokebot.runtime import (
    login_client,
    get_runtime_controls,
    retry_network_call,
    get_int_env,
    get_float_env,
    mask_sensitive,
)
from thejokebot import state as _state
from thejokebot.paths import RESOURCES_DIR

_UNFOLLOW_CONFIG = runtime_config.get_unfollow_config()
DEFAULT_UNFOLLOW_MAX_ACTIONS = _UNFOLLOW_CONFIG["max_actions"]
DEFAULT_UNFOLLOW_BATCH_SIZE = _UNFOLLOW_CONFIG["batch_size"]
DEFAULT_UNFOLLOW_BATCH_PAUSE_SECONDS = _UNFOLLOW_CONFIG["batch_pause_seconds"]
DEFAULT_IGNORABLE_USERNAMES = tuple(_UNFOLLOW_CONFIG["default_ignorable_handles"])
DEFAULT_IGNORABLE_DIDS = frozenset(_UNFOLLOW_CONFIG["default_ignorable_dids"])
_STARTER_PACK_CONFIG_PATH = RESOURCES_DIR / "jokebot_starter_pack.json"
_LIST_URI_PATTERN = re.compile(r"^at://[^/\s]+/app\.bsky\.graph\.list/[^/?#\s]+$")


class UnfollowProtectionError(RuntimeError):
    """Raised when configured unfollow protections cannot be verified."""


def get_unfollow_controls():
    """Read unfollow safety controls from environment variables."""
    return {
        "max_actions": get_int_env(
            "BLUESKY_UNFOLLOW_MAX_ACTIONS",
            default=DEFAULT_UNFOLLOW_MAX_ACTIONS,
            minimum=0,
        ),
        "batch_size": get_int_env(
            "BLUESKY_UNFOLLOW_BATCH_SIZE",
            default=DEFAULT_UNFOLLOW_BATCH_SIZE,
            minimum=1,
        ),
        "batch_pause_seconds": get_float_env(
            "BLUESKY_UNFOLLOW_BATCH_PAUSE_SECONDS",
            default=DEFAULT_UNFOLLOW_BATCH_PAUSE_SECONDS,
            minimum=0.0,
        ),
    }


def select_unfollow_candidates(
    following_map, follower_dids, ignorable_dids, max_actions
):
    """Return deterministic DID candidates to unfollow with an optional safety cap."""
    candidates = sorted(
        did
        for did in following_map
        if did not in follower_dids and did not in ignorable_dids
    )
    if max_actions > 0:
        return candidates[:max_actions]
    return candidates


def _is_rate_limited_error(exc):
    text = str(exc).lower()
    return (
        "429" in text
        or "too many requests" in text
        or "rate limit" in text
        or "throttle" in text
    )


def _load_source_list_uri(config_path=_STARTER_PACK_CONFIG_PATH):
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise UnfollowProtectionError(
            "Unable to read starter-pack protection configuration"
        ) from exc
    except ValueError as exc:
        raise UnfollowProtectionError(
            "Starter-pack protection configuration is invalid JSON"
        ) from exc

    if not isinstance(payload, dict):
        raise UnfollowProtectionError(
            "Starter-pack protection configuration is invalid"
        )

    starter_pack = payload.get("starter_pack")
    if not isinstance(starter_pack, dict):
        raise UnfollowProtectionError("Starter-pack protection settings are missing")

    enabled = starter_pack.get("enabled")
    if enabled is False:
        return ""
    if enabled is not True:
        raise UnfollowProtectionError(
            "Starter-pack protection enabled setting is invalid"
        )

    uri = starter_pack.get("source_list_uri")
    if not isinstance(uri, str) or not _LIST_URI_PATTERN.fullmatch(uri.strip()):
        raise UnfollowProtectionError(
            "Enabled starter-pack protection has no valid source-list URI"
        )
    return uri.strip()


def _fetch_list_member_dids(client, list_uri):
    return fetch_list_member_dids(
        client,
        list_uri,
        description="fetching protected starter-pack list members",
    )


def _resolve_ignorable_dids(client, ignorable_usernames):
    """Resolve a list of usernames to DIDs; return them as a set."""
    ignorable_dids: set[str] = set()
    for ignorable_username in ignorable_usernames:
        masked_handle = mask_sensitive(ignorable_username)
        try:
            profile = retry_network_call(
                lambda current_username=ignorable_username: client.get_profile(
                    current_username
                ),
                description=f"resolving profile {masked_handle}",
            )
            did = getattr(profile, "did", None)
            if not did and isinstance(profile, dict):
                did = profile.get("did")
            if not isinstance(did, str) or not did.strip().startswith("did:"):
                raise UnfollowProtectionError(
                    f"No valid DID found for protected handle {masked_handle}"
                )
            did = did.strip()
            ignorable_dids.add(did)
            print(
                f"{Fore.GREEN}Resolved username {masked_handle} to DID {mask_sensitive(did)}{Style.RESET_ALL}"
            )
        except (
            ValueError,
            requests.RequestException,
            TimeoutError,
            atproto_client.exceptions.NetworkError,
            atproto_client.exceptions.BadRequestError,
        ) as exc:
            raise UnfollowProtectionError(
                f"Failed to resolve protected handle {masked_handle} ({type(exc).__name__})"
            ) from exc
    return ignorable_dids


def _reconcile_follow_grace_from_following(state, following_map):
    """Reconcile follow-grace entries using observed current follows.

    Returns a tuple ``(newly_graced_count, is_bootstrap)`` where bootstrap means
    this run had no previous following snapshot and used a one-time full backfill.
    """
    _state.prune_follow_grace(state)

    current_following_dids = set(following_map)
    previous_snapshot_dids = _state.get_following_snapshot_dids(state)
    is_bootstrap = len(previous_snapshot_dids) == 0
    if is_bootstrap:
        newly_followed_dids = current_following_dids
    else:
        newly_followed_dids = current_following_dids - previous_snapshot_dids

    active_grace_dids = _state.get_follow_grace_dids(state)
    newly_graced_count = 0
    for did in sorted(newly_followed_dids):
        if did in active_grace_dids:
            continue
        _state.record_follow_grace(state, did, source="manual_reconciled")
        newly_graced_count += 1

    _state.set_following_snapshot_dids(state, current_following_dids)
    return newly_graced_count, is_bootstrap


def _select_unfollow_from_state(
    state, following_map, follower_dids, ignorable_dids, max_actions
):
    """Reconcile grace and compute candidates from one state snapshot."""
    newly_graced_count, is_bootstrap = _reconcile_follow_grace_from_following(
        state, following_map
    )
    if is_bootstrap:
        print(
            f"{Fore.YELLOW}No previous follow snapshot found; bootstrapped grace for current follows.{Style.RESET_ALL}"
        )
    if newly_graced_count > 0:
        print(
            f"{Fore.GREEN}Reconciled {newly_graced_count} newly observed follow(s) into grace.{Style.RESET_ALL}"
        )

    follow_grace_dids = _state.get_follow_grace_dids(state)
    ignorable_dids |= content_creators.get_protected_dids(state)
    if follow_grace_dids:
        ignorable_dids |= follow_grace_dids
        print(
            f"{Fore.GREEN}Loaded {len(follow_grace_dids)} follow-grace DID(s) "
            f"within the {_state.FOLLOW_RESPONSE_GRACE_PERIOD_DAYS}-day response window.{Style.RESET_ALL}"
        )

    to_unfollow_all = select_unfollow_candidates(
        following_map, follower_dids, ignorable_dids, max_actions=0
    )
    to_unfollow = select_unfollow_candidates(
        following_map, follower_dids, ignorable_dids, max_actions=max_actions
    )

    return state, to_unfollow_all, to_unfollow


def _prepare_unfollow_candidates(
    following_map, follower_dids, ignorable_dids, max_actions, dry_run=False
):
    def prepare(latest_state):
        _state.prune_unfollow_history(latest_state)
        return _select_unfollow_from_state(
            latest_state, following_map, follower_dids, ignorable_dids, max_actions
        )

    if dry_run:
        return prepare(_state.load_state(required="social"))
    return _state.update_state(prepare, domains="social")


def _checkpoint_unfollow(did):
    def record(latest_state):
        latest_state["unfollow_history"].get("pending", {}).pop(did, None)
        _state.record_unfollow(latest_state, did)
        _state.prune_unfollow_history(latest_state)

    _state.update_state(record, domains="social")


def _unfollow_one(client, state, did, uri, dry_run):
    masked_did = mask_sensitive(did)
    if dry_run:
        print(f"{Fore.YELLOW}[DRY-RUN] Would unfollow {masked_did}{Style.RESET_ALL}")
        return True, False
    try:
        retry_network_call(
            lambda: client.unfollow(uri),
            description=f"unfollowing {masked_did}",
        )
    except (
        ValueError,
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
        atproto_client.exceptions.BadRequestError,
    ) as exc:
        print(f"{Fore.RED}Failed to unfollow {masked_did}: {exc}{Style.RESET_ALL}")
        return False, _is_rate_limited_error(exc)
    _checkpoint_unfollow(did)
    _state.record_unfollow(state, did)
    print(f"{Fore.GREEN}Unfollowed {masked_did}{Style.RESET_ALL}")
    return True, False


def _pause_after_unfollow(
    index, total, action_delay_seconds, batch_size, batch_pause_seconds
):
    if action_delay_seconds > 0 and index < total:
        time.sleep(action_delay_seconds)
    if (
        batch_size > 0
        and batch_pause_seconds > 0
        and index % batch_size == 0
        and index < total
    ):
        print(
            f"{Fore.YELLOW}Batch boundary reached ({index}/{total}). "
            f"Pausing for {batch_pause_seconds:.2f}s.{Style.RESET_ALL}"
        )
        time.sleep(batch_pause_seconds)


def _execute_unfollow_loop(
    client,
    state,
    to_unfollow,
    following_map,
    dry_run,
    action_delay_seconds,
    batch_size,
    batch_pause_seconds,
):
    """Iterate over to_unfollow and perform unfollow actions.

    Returns ``(unfollowed_count, failed_count, skipped_missing_uri, stop_early)``.
    """
    unfollowed_count = 0
    failed_count = 0
    skipped_missing_uri = 0
    stop_early = False

    if activity.enabled() and not dry_run and to_unfollow:

        def reserve(latest):
            latest["unfollow_history"]["pending"] = {
                did: following_map[did] for did in to_unfollow if following_map.get(did)
            }

        _state.update_state(reserve, domains="social")
        activity.checkpoint("social")

    for i, did in enumerate(to_unfollow, start=1):
        masked_did = mask_sensitive(did)
        uri = following_map.get(did)
        if not uri:
            print(
                f"{Fore.RED}No URI found for {masked_did}, skipping...{Style.RESET_ALL}"
            )
            skipped_missing_uri += 1
            continue

        print(
            f"{Fore.YELLOW}({i}/{len(to_unfollow)}) Unfollowing {masked_did}...{Style.RESET_ALL}"
        )
        succeeded, rate_limited = _unfollow_one(client, state, did, uri, dry_run)
        unfollowed_count += int(succeeded)
        failed_count += int(not succeeded)
        if rate_limited:
            print(
                f"{Fore.RED}Rate limit/throttle detected. "
                f"Stopping early to avoid account risk.{Style.RESET_ALL}"
            )
            stop_early = True
            break
        _pause_after_unfollow(
            i,
            len(to_unfollow),
            action_delay_seconds,
            batch_size,
            batch_pause_seconds,
        )

    return unfollowed_count, failed_count, skipped_missing_uri, stop_early


def unfollow_users():
    # List of usernames to ignore (configurable via BLUESKY_UNFOLLOW_IGNORE env var)
    default_ignorable = list(DEFAULT_IGNORABLE_USERNAMES)
    env_ignorable = os.getenv("BLUESKY_UNFOLLOW_IGNORE", "")
    ignorable_usernames = default_ignorable + [
        u.strip() for u in env_ignorable.split(",") if u.strip()
    ]
    ignorable_usernames = list(set(ignorable_usernames))  # Deduplicate
    controls = get_runtime_controls()
    dry_run = controls["dry_run"]
    action_delay_seconds = controls["action_delay_seconds"]
    unfollow_controls = get_unfollow_controls()
    max_actions = unfollow_controls["max_actions"]
    batch_size = unfollow_controls["batch_size"]
    batch_pause_seconds = unfollow_controls["batch_pause_seconds"]

    if dry_run:
        print(
            f"{Fore.YELLOW}Dry-run mode enabled. Unfollow actions will not be executed.{Style.RESET_ALL}"
        )
    if action_delay_seconds > 0:
        print(
            f"{Fore.YELLOW}Action delay enabled: {action_delay_seconds:.2f}s between actions.{Style.RESET_ALL}"
        )
    cap_text = "no cap" if max_actions == 0 else str(max_actions)
    print(
        f"{Fore.YELLOW}Unfollow safety controls: max_actions={cap_text}, "
        f"batch_size={batch_size}, batch_pause={batch_pause_seconds:.2f}s.{Style.RESET_ALL}"
    )

    try:
        print(f"{Fore.YELLOW}Logging in to Bluesky...{Style.RESET_ALL}")
        client, _username = login_client()
        print(f"{Fore.GREEN}Successfully logged in to Bluesky.{Style.RESET_ALL}")
    except (
        ValueError,
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
        atproto_client.exceptions.BadRequestError,
    ) as exc:
        print(f"{Fore.RED}Login failed: {exc}{Style.RESET_ALL}")
        return 1

    try:
        user_did = client.me.did
        print(
            f"{Fore.YELLOW}Fetching followers and following for account.{Style.RESET_ALL}"
        )

        if activity.enabled() and not dry_run:
            follow_records.reconcile_pending_follows(
                client, _state.load_state(required="social")
            )
        followers = fetch_paginated_data(
            client.get_followers,
            user_did,
            max_pages=FULL_GRAPH_MAX_PAGES,
            max_runtime_seconds=FULL_GRAPH_MAX_RUNTIME_SECONDS,
            require_complete=True,
        )
        following = fetch_paginated_data(
            client.get_follows,
            user_did,
            max_pages=FULL_GRAPH_MAX_PAGES,
            max_runtime_seconds=FULL_GRAPH_MAX_RUNTIME_SECONDS,
            require_complete=True,
        )

        follower_dids = {follower.did for follower in followers}
        following_map = {follow.did: follow.viewer.following for follow in following}

        ignorable_dids = _resolve_ignorable_dids(client, ignorable_usernames)
        ignorable_dids.update(DEFAULT_IGNORABLE_DIDS)

        source_list_uri = _load_source_list_uri()
        if source_list_uri:
            protected_list_dids = _fetch_list_member_dids(client, source_list_uri)
            ignorable_dids |= protected_list_dids
            print(
                f"{Fore.GREEN}Loaded {len(protected_list_dids)} protected DID(s) "
                f"from source list {mask_sensitive(source_list_uri)}.{Style.RESET_ALL}"
            )

        ignorable_dids |= content_creators.sync_protections(
            client, _state.load_state(required="social"), dry_run
        )

        state, to_unfollow_all, to_unfollow = _prepare_unfollow_candidates(
            following_map,
            follower_dids,
            ignorable_dids,
            max_actions,
            dry_run=dry_run,
        )

        print(
            f"{Fore.RED}Found {len(to_unfollow_all)} users to unfollow "
            f"(excluding ignorable accounts).{Style.RESET_ALL}"
        )
        if len(to_unfollow) < len(to_unfollow_all):
            print(
                f"{Fore.YELLOW}Safety cap active: processing first {len(to_unfollow)} this run. "
                f"Re-run workflow for next batch.{Style.RESET_ALL}"
            )

        unfollowed_count, failed_count, skipped_missing_uri, stop_early = (
            _execute_unfollow_loop(
                client,
                state,
                to_unfollow,
                following_map,
                dry_run,
                action_delay_seconds,
                batch_size,
                batch_pause_seconds,
            )
        )

        if stop_early:
            print(
                f"{Fore.YELLOW}Run stopped early after throttle detection. "
                f"Wait before running the next batch.{Style.RESET_ALL}"
            )

        print(
            f"{Fore.GREEN}Summary: processed={len(to_unfollow)}, "
            f"unfollowed={unfollowed_count}, failed={failed_count}, "
            f"missing_uri={skipped_missing_uri}.{Style.RESET_ALL}"
        )
        print(f"{Fore.GREEN}Unfollow actions completed! 🎉{Style.RESET_ALL}")
        return 0
    except (
        IncompletePaginationError,
        UnfollowProtectionError,
        ValueError,
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
        atproto_client.exceptions.BadRequestError,
    ) as exc:
        print(f"{Fore.RED}An unexpected error occurred: {exc}{Style.RESET_ALL}")
        return 1


def main() -> int:
    return unfollow_users()


if __name__ == "__main__":
    raise SystemExit(main())
