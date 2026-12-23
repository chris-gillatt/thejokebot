"""Follow back followers who are not yet followed by the bot."""

import time

import atproto_client.exceptions
import requests
from atproto_core.exceptions import AtProtocolError
from colorama import Fore, Style

from thejokebot import state as bot_state
from thejokebot import state_transactions
from thejokebot.followers import FULL_GRAPH_MAX_PAGES as MAX_PAGES
from thejokebot.followers import FULL_GRAPH_MAX_RUNTIME_SECONDS as MAX_RUNTIME_SECONDS
from thejokebot.followers import fetch_paginated_data
from thejokebot.follow_records import (
    follow_account,
    reconcile_pending_follows,
    reserve_batch,
    verify_follow_receipt,
)
from thejokebot.runtime import mask_sensitive

PAGE_LIMIT = 100
MAX_RECONCILIATION_PASSES = 3
SETTLE_SECONDS = 5


class FollowBackVerificationError(RuntimeError):
    """Keep unresolved accounts out of later follow batches in this run."""

    def __init__(self, message: str, excluded: set[str]):
        super().__init__(message)
        self.excluded = excluded


def _read_graph(client) -> tuple[set[str], set[str]]:
    def fetch(method):
        profiles = fetch_paginated_data(
            method,
            actor=client.me.did,
            limit=PAGE_LIMIT,
            max_pages=MAX_PAGES,
            max_runtime_seconds=MAX_RUNTIME_SECONDS,
            require_complete=True,
        )
        return {profile.did for profile in profiles}

    return fetch(client.get_followers), fetch(client.get_follows)


def _record_initial_graph(state, summary, follower_dids, following_dids):
    if "follow_graph" in summary:
        summary["follow_graph"] = (time.time(), follower_dids - following_dids)
    state_transactions.apply(
        state,
        lambda latest, current_followers=follower_dids: (
            bot_state.reconcile_acquisition_cohorts(latest, current_followers)
        ),
    )


def _verify_missing_follows(client, state, missing, following, summary):
    try:
        confirmed = {
            did for did in sorted(missing) if verify_follow_receipt(client, state, did)
        }
    except (
        ValueError,
        requests.RequestException,
        TimeoutError,
        AtProtocolError,
    ) as exc:
        summary["failed"] += 1
        raise FollowBackVerificationError(
            "Could not verify follow receipts against Bluesky.", following | missing
        ) from exc
    if confirmed:
        print(
            f"Verified {len(confirmed)} follow record(s) missing from the following list."
        )
        following.update(confirmed)


def _follow_candidates(
    client,
    state,
    candidates,
    dry_run,
    action_delay_seconds,
    attempted_dids,
    summary,
):
    for index, did in enumerate(candidates, start=1):
        attempted_dids.add(did)
        masked_did = mask_sensitive(did)
        print(
            f"{Fore.YELLOW}({index}/{len(candidates)}) Following "
            f"{masked_did}...{Style.RESET_ALL}"
        )
        if dry_run:
            print(f"{Fore.YELLOW}[DRY-RUN] Would follow {masked_did}{Style.RESET_ALL}")
            summary["follow_back_added"] += 1
        else:
            try:
                follow_account(client, state, did, "followback")
                print(f"{Fore.GREEN}Followed {masked_did}{Style.RESET_ALL}")
                summary["follow_back_added"] += 1
            except (
                requests.RequestException,
                TimeoutError,
                atproto_client.exceptions.NetworkError,
            ) as exc:
                print(
                    f"{Fore.RED}Failed to follow {masked_did}: {exc}{Style.RESET_ALL}"
                )
                summary["failed"] += 1

        if action_delay_seconds > 0 and index < len(candidates):
            time.sleep(action_delay_seconds)


def follow_back(
    client,
    dry_run: bool,
    action_delay_seconds: float,
    summary: dict | None = None,
    state: dict | None = None,
) -> set[str]:
    """Follow actionable followers and return the last complete following snapshot."""
    if summary is None:
        summary = {}
    if state is None:
        state = bot_state.load_state(required="social")
    if not dry_run:
        reconcile_pending_follows(client, state)
    manual_blocks = bot_state.get_manually_excluded_dids(state)
    print(
        f"{Fore.YELLOW}Fetching followers and following for account.{Style.RESET_ALL}"
    )

    attempted_dids: set[str] = set()
    observed_candidate_dids: set[str] = set()
    remaining_dids: set[str] = set()
    following_dids: set[str] = set()
    summary["follow_back_candidates"] = 0
    summary["follow_back_added"] = 0
    summary["failed"] = 0

    for pass_number in range(1, MAX_RECONCILIATION_PASSES + 2):
        follower_dids, following_dids = _read_graph(client)
        if not dry_run:
            _verify_missing_follows(
                client,
                state,
                follower_dids - following_dids - manual_blocks,
                following_dids,
                summary,
            )
        if pass_number == 1 and not dry_run:
            _record_initial_graph(state, summary, follower_dids, following_dids)
        remaining_dids = follower_dids - following_dids - manual_blocks
        observed_candidate_dids |= remaining_dids
        summary["follow_back_candidates"] = len(observed_candidate_dids)

        if not remaining_dids:
            print(
                f"{Fore.GREEN}Verified that all actionable followers are "
                f"followed back.{Style.RESET_ALL}"
            )
            print(f"{Fore.GREEN}Follow-back completed.{Style.RESET_ALL}")
            return following_dids

        if pass_number > MAX_RECONCILIATION_PASSES:
            break

        candidates = sorted(remaining_dids - attempted_dids)
        print(
            f"{Fore.GREEN}Follow-back pass {pass_number}: found "
            f"{len(remaining_dids)} actionable follower(s), "
            f"{len(candidates)} not yet attempted.{Style.RESET_ALL}"
        )
        granted = reserve_batch(client, candidates, "followback", dry_run)
        _follow_candidates(
            client,
            state,
            candidates[:granted],
            dry_run,
            action_delay_seconds,
            attempted_dids,
            summary,
        )

        if dry_run or granted < len(candidates):
            print(f"{Fore.GREEN}Follow-back pass complete.{Style.RESET_ALL}")
            return following_dids

        time.sleep(SETTLE_SECONDS)

    summary["failed"] += len(remaining_dids)
    raise FollowBackVerificationError(
        "Follow-back did not converge after "
        f"{MAX_RECONCILIATION_PASSES} reconciliation passes; "
        f"{len(remaining_dids)} actionable follower(s) remain.",
        following_dids | remaining_dids,
    )
