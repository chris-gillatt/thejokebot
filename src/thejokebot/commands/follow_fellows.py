import random
import time

import requests

import atproto_client.exceptions
from thejokebot import config as runtime_config
from thejokebot import state as bot_state
from thejokebot.discovery_feeds import eligible_author_dids, fetch_saved_feed_users
from thejokebot.follow_candidates import eligible_follow_candidate_dids
from thejokebot.follow_records import (
    follow_account,
    reconcile_pending_follows,
    reserve_batch,
)
from thejokebot.runtime import (
    get_runtime_controls,
    login_client,
    mask_sensitive,
    retry_network_call,
)

_FOLLOW_FELLOWS_CONFIG = runtime_config.get_follow_fellows_config()

# Limits
soft_tag_limit = _FOLLOW_FELLOWS_CONFIG["per_tag_limit"]
global_follow_limit = _FOLLOW_FELLOWS_CONFIG["global_follow_limit"]
min_follow_target = _FOLLOW_FELLOWS_CONFIG.get("min_follow_target", global_follow_limit)
search_limit = _FOLLOW_FELLOWS_CONFIG["search_limit"]
hashtags = _FOLLOW_FELLOWS_CONFIG["hashtags"]


def fetch_users_for_tag(client, tag: str):
    print(f"Searching posts with hashtag #{tag}...")
    try:
        resp = retry_network_call(
            lambda: client.app.bsky.feed.search_posts(
                {
                    "q": f"#{tag}",
                    "tag": [tag],
                    "limit": search_limit,
                    "sort": "latest",
                }
            ),
            description=f"searching posts for #{tag}",
        )
        users = eligible_author_dids(post.author for post in resp.posts)
        print(f"Found {len(users)} users for #{tag}")
        return users
    except (
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
    ) as exc:
        print(f"Exception during search for #{tag}: {exc}")
        return []


def follow(client, did: str, state: dict | None = None):
    masked_did = mask_sensitive(did)
    try:
        follow_account(client, state, did, "discovery")
        return True
    except (
        requests.RequestException,
        TimeoutError,
        atproto_client.exceptions.NetworkError,
    ) as exc:
        print(f"Unexpected error trying to follow {masked_did}: {exc}")
        return False


def _take_unseen_users(tag, users, seen, limit):
    selected = []
    if limit <= 0:
        return selected
    for user in users:
        if user in seen:
            continue
        seen.add(user)
        selected.append((tag, user))
        if len(selected) >= limit:
            break
    return selected


def select_users(tag_users, tag_order, per_tag_limit, overall_limit):
    selected_users = []
    seen = set()

    for tag in tag_order:
        selected_users.extend(
            _take_unseen_users(tag, tag_users[tag], seen, per_tag_limit)
        )

    for tag in tag_order:
        additional_needed = overall_limit - len(selected_users)
        if additional_needed <= 0:
            break
        selected_users.extend(
            _take_unseen_users(tag, tag_users[tag], seen, additional_needed)
        )

    return selected_users[:overall_limit]


def _build_eligible_source_users(client, hashtags, unfollowed_dids, feed_offset):
    """Combine saved feeds and tags under the same exclusions and selection budget."""
    sources, next_feed_offset = fetch_saved_feed_users(
        client, limit=search_limit, offset=feed_offset
    )
    sources.update({tag: fetch_users_for_tag(client, tag) for tag in hashtags})
    excluded = unfollowed_dids | {client.me.did}
    eligible_dids = eligible_follow_candidate_dids(
        client, {did for users in sources.values() for did in users} - excluded
    )
    candidates = {
        source: [did for did in users if did in eligible_dids]
        for source, users in sources.items()
    }
    return candidates, next_feed_offset


def _execute_follow_loop(
    client, selected_users, dry_run, action_delay_seconds, state=None
):
    """Follow selected_users; return the DIDs that need follow-grace records."""
    followed_dids = []
    for i, (tag, did) in enumerate(selected_users, start=1):
        masked_did = mask_sensitive(did)
        if dry_run:
            print(f"[DRY-RUN] Would follow {masked_did} (source={tag})")
        else:
            if follow(client, did, state):
                followed_dids.append(did)

        if action_delay_seconds > 0 and i < len(selected_users):
            time.sleep(action_delay_seconds)

    return followed_dids


def _successful_tag_counts(selected_users, followed_dids, tags):
    followed_did_set = set(followed_dids)
    counts = {tag: 0 for tag in tags}
    for tag, did in selected_users:
        if did in followed_did_set:
            counts[tag] += 1
    return counts


def _persist_follow_fellows_state(
    followed_dids, rotation_step, total_tags, next_feed_offset=None
):
    def apply_follow_fellows_state_updates(latest_state):
        if followed_dids:
            bot_state.advance_follow_fellows_tag_offset(
                latest_state, rotation_step, total_tags
            )
        if next_feed_offset is not None:
            latest_state["follow_fellows"]["feed_offset"] = next_feed_offset

    bot_state.update_state(
        apply_follow_fellows_state_updates,
        domains="social",
    )


def main():
    print("Starting fellow-follow discovery script...")
    client, _username = login_client()
    print("Authenticated successfully.")
    controls = get_runtime_controls()
    dry_run = controls["dry_run"]
    action_delay_seconds = controls["action_delay_seconds"]

    if dry_run:
        print("Dry-run mode enabled. Follow actions will not be executed.")
    if action_delay_seconds > 0:
        print(f"Action delay enabled: {action_delay_seconds:.2f}s between actions.")

    state = bot_state.load_state(required="social")
    if not dry_run:
        reconcile_pending_follows(client, state)
    unfollowed_dids = bot_state.get_unfollowed_dids(state)
    tag_offset = bot_state.get_follow_fellows_tag_offset(state)
    rotated_hashtags = hashtags[tag_offset:] + hashtags[:tag_offset]
    if unfollowed_dids:
        print(
            f"{len(unfollowed_dids)} DID(s) in unfollow history — excluded from candidates."
        )

    feed_offset = state["follow_fellows"].get("feed_offset", 0)
    tag_users, next_feed_offset = _build_eligible_source_users(
        client, hashtags, unfollowed_dids, feed_offset
    )
    source_order = [source for source in tag_users if source.startswith("feed:")]
    source_order.extend(rotated_hashtags)

    print("\nEligible users before redistribution:")
    for tag, users in tag_users.items():
        print(f"  {tag}: {len(users)} users")

    follow_target = random.randint(min_follow_target, global_follow_limit)
    print(f"Follow target for this run: {follow_target}")
    selected_users = select_users(
        tag_users,
        source_order,
        per_tag_limit=soft_tag_limit,
        overall_limit=follow_target,
    )

    granted = reserve_batch(
        client, [did for _, did in selected_users], "discovery", dry_run
    )
    selected_users = selected_users[:granted]
    print("\nFinal discovery-source breakdown:")
    tag_counts = {tag: 0 for tag in source_order}
    for tag, _ in selected_users:
        tag_counts[tag] += 1
    for tag in source_order:
        print(f"  {tag}: {tag_counts[tag]} users")

    print(f"Total users to follow: {len(selected_users)}\n")

    followed_dids = _execute_follow_loop(
        client, selected_users, dry_run, action_delay_seconds, state
    )

    if not dry_run and (followed_dids or next_feed_offset != feed_offset):
        rotation_step = max(1, len(hashtags) // 2)
        _persist_follow_fellows_state(
            followed_dids, rotation_step, len(hashtags), next_feed_offset
        )

    followed_tag_counts = _successful_tag_counts(
        selected_users, followed_dids, source_order
    )

    print("\nFollowed users by discovery source:")
    for tag in source_order:
        print(f"  {tag}: {followed_tag_counts[tag]} users")

    print(
        "Discovery summary: "
        f"selected={len(selected_users)}, followed={len(followed_dids)}, "
        f"failed={0 if dry_run else len(selected_users) - len(followed_dids)}, "
        f"dry_run={str(dry_run).lower()}."
    )

    print("\nFollow fellows script completed.")


if __name__ == "__main__":
    main()
