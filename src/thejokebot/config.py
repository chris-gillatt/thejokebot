import copy
import json
import math
import re
from pathlib import Path

from thejokebot.paths import RESOURCES_DIR

_CONFIG_PATH = RESOURCES_DIR / "jokebot_runtime_config.json"
DERIVED_UNFOLLOW_MAX_ACTIONS = "follow_fellows_monthly_capacity"
FOLLOW_CAPACITY_WEEKS = 4
_DEFAULT_POSTING_TAG = "#dadjoke"
_DEFAULT_JOKE_REQUEST_PHRASES = (
    "tell me a joke",
    "tell us a joke",
    "give me a joke",
    "joke please",
    "joke, please",
)


def _count_cron_field_values(field, minimum, maximum):
    if field == "*":
        return maximum - minimum + 1
    if field.startswith("*/"):
        try:
            step = int(field[2:])
        except ValueError:
            return None
        if step <= 0:
            return None
        span = maximum - minimum + 1
        return (span + step - 1) // step

    values = field.split(",")
    if not values or any(not value.strip().isdigit() for value in values):
        return None
    parsed = [int(value.strip()) for value in values]
    if any(value < minimum or value > maximum for value in parsed):
        return None
    return len(parsed)


def _cron_weekly_cadence(day_of_month, month, day_of_week):
    if day_of_month == "*" and month == "*":
        if day_of_week == "*":
            return 7.0
        return _count_cron_field_values(day_of_week, 0, 6)

    if not day_of_month.isdigit() or day_of_week != "*":
        return None
    if month == "*":
        return 1.0 / 4.345
    if not month.startswith("*/"):
        return None
    try:
        month_step = int(month[2:])
    except ValueError:
        return None
    if month_step <= 0:
        return None
    return 1.0 / (4.345 * month_step)


def estimate_runs_per_week(cron):
    parts = cron.split()
    if len(parts) != 5:
        return None
    minute, hour, day_of_month, month, day_of_week = parts
    minute_count = _count_cron_field_values(minute, 0, 59)
    hour_count = _count_cron_field_values(hour, 0, 23)
    if minute_count is None or hour_count is None:
        return None
    weekly_cadence = _cron_weekly_cadence(day_of_month, month, day_of_week)
    if weekly_cadence is None:
        return None
    return float(minute_count * hour_count * weekly_cadence)


def _normalise_unfollow_max_actions(value):
    if value == DERIVED_UNFOLLOW_MAX_ACTIONS:
        return value
    return _ensure_int(value, minimum=0, field_name="unfollow.max_actions")


def _resolve_unfollow_max_actions(cfg):
    if cfg["unfollow"]["max_actions"] != DERIVED_UNFOLLOW_MAX_ACTIONS:
        return
    follow_runs_per_week = estimate_runs_per_week(
        cfg["workflow_schedules"].get("bluesky_follow_fellows", "")
    )
    if follow_runs_per_week is None:
        raise ValueError(
            "unfollow.max_actions cannot be derived from the follow-fellows schedule."
        )
    cfg["unfollow"]["max_actions"] = math.ceil(
        cfg["follow_fellows"]["global_follow_limit"]
        * follow_runs_per_week
        * FOLLOW_CAPACITY_WEEKS
    )


_DEFAULT_CONFIG = {
    "schema_version": 1,
    "posting": {
        "days_limit": 730,
        "max_attempts": 5,
        "max_post_chars": 300,
        "tag_pool": [
            _DEFAULT_POSTING_TAG,
            "#dadjokes",
            "#joke",
            "#jokes",
            "#humour",
            "#humor",
            "#humoursky",
            "#humorsky",
            "#jokesky",
            "#momjokes",
            "#mumjokes",
            "#groan",
            "#puns",
            "#pun",
            "#punny",
            "#divertido",
            "#funny",
        ],
        "hashtags": ["#jokes", _DEFAULT_POSTING_TAG, "#funny"],
        "tag_fallback": "#joke",
        "tag_default": _DEFAULT_POSTING_TAG,
        "tag_max_count": 3,
        "tag_similarity_groups": [
            ["dadjoke", "dadjokes"],
            ["joke", "jokes"],
            ["humour", "humor"],
            ["humoursky", "humorsky"],
            ["pun", "puns"],
            ["momjokes", "mumjokes"],
        ],
    },
    "follow_fellows": {
        "per_tag_limit": 12,
        "global_follow_limit": 150,
        "search_limit": 100,
        "hashtags": [
            "followback",
            "dadjoke",
            "dadjokes",
            "joke",
            "jokes",
            "humour",
            "humor",
            "humoursky",
            "humorsky",
            "jokesky",
            "momjokes",
            "mumjokes",
            "groan",
            "puns",
            "pun",
            "punny",
            "divertido",
            "funny",
            "meme",
            "memes",
        ],
    },
    "repost_reviews": {"max_post_age_days": 7},
    "unfollow": {
        "max_actions": DERIVED_UNFOLLOW_MAX_ACTIONS,
        "batch_size": 50,
        "batch_pause_seconds": 60.0,
        "default_ignorable_handles": [
            "theonion.bsky.social",
            "thatericalper.com",
            "wholesomememe.bsky.social",
            "groandeck.bsky.social",
            "dehler55.bsky.social",
            "dadreplybot.bsky.social",
            "docatcdi.com",
            "chthonicionic.bsky.social",
            "bodegacats.bsky.social",
        ],
        "default_ignorable_dids": ["did:plc:5imc6tdrt2ale7zg6ea7bt6d"],
    },
    "follows_and_likes": {
        "like_max_pages": 5,
        "like_page_limit": 100,
        "interaction_follow_max_pages": 5,
        "interaction_follow_page_limit": 100,
        "content_follow_max_actions": 10,
        "joke_requests": {
            "enabled": True,
            "phrases": list(_DEFAULT_JOKE_REQUEST_PHRASES),
            "max_replies": 6,
            "max_replies_per_person": 2,
            "max_pages": 5,
            "page_limit": 100,
            "bootstrap_lookback_seconds": 10800,
        },
    },
    "reports": {
        "max_pages": 3,
        "page_limit": 100,
    },
    "workflow_schedules": {
        "bluesky_post_joke": "0 0,4,8,12,16,20 * * *",
        "bluesky_dashboard": "30 0,6,12,18 * * *",
        "bluesky_follows_and_likes": "20 */2 * * *",
        "bluesky_follow_fellows": "10 1 * * 3,5",
        "bluesky_unfollow": "10 13 1 * *",
        "bluesky_process_reports": "40 */4 * * *",
        "bluesky_review_reposts": "15 9 * * *",
        "bluesky_validate_unfollow_ignore": "0 9 1 * *",
    },
}

_cached_runtime_config = None


def _deep_merge(base, override):
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _ensure_int(value, minimum, field_name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer.")
    if value < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}.")
    return value


def _ensure_number(value, minimum, field_name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number.")
    if value < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}.")
    return float(value)


def _ensure_bool(value, field_name):
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean.")
    return value


def _ensure_string_list(value, field_name):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{field_name} must be a non-empty list.")

    result = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise ValueError(f"{field_name}[{index}] must be a string.")
        text = item.strip()
        if not text:
            raise ValueError(f"{field_name}[{index}] must not be empty.")
        result.append(text)
    return result


def _normalise_protected_dids(value):
    if value == []:
        return []
    field_name = "unfollow.default_ignorable_dids"
    dids = _ensure_string_list(value, field_name)
    for did in dids:
        if not re.fullmatch(
            r"did:[a-z0-9]+:[A-Za-z0-9._:%-]*[A-Za-z0-9._-]",
            did,
        ):
            raise ValueError(f"{field_name} must contain valid DIDs")
    return dids


def _validate_posting_tag_field(posting: dict, field: str) -> None:
    raw = posting.get(field, "")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"posting.{field} must be a non-empty string.")
    raw = raw.strip()
    if not raw.startswith("#"):
        raise ValueError(f"posting.{field} must start with '#'.")
    posting[field] = raw


def _validate_posting_similarity_groups(posting: dict) -> None:
    raw_groups = posting.get("tag_similarity_groups", [])
    if not isinstance(raw_groups, list):
        raise ValueError("posting.tag_similarity_groups must be a list.")
    validated_groups = []
    for gi, group in enumerate(raw_groups):
        if not isinstance(group, list):
            raise ValueError(f"posting.tag_similarity_groups[{gi}] must be a list.")
        validated_group = []
        for ti, item in enumerate(group):
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"posting.tag_similarity_groups[{gi}][{ti}] must be a non-empty string."
                )
            item = item.strip()
            if item.startswith("#"):
                raise ValueError(
                    f"posting.tag_similarity_groups[{gi}][{ti}] must not start with '#'."
                )
            validated_group.append(item)
        validated_groups.append(validated_group)
    posting["tag_similarity_groups"] = validated_groups


def _validate_posting_tag_config(posting: dict) -> None:
    """Validate and normalise the posting tag fields in place."""
    _validate_posting_tag_field(posting, "tag_fallback")
    _validate_posting_tag_field(posting, "tag_default")

    posting["tag_max_count"] = _ensure_int(
        posting.get("tag_max_count", 3), minimum=1, field_name="posting.tag_max_count"
    )
    if posting["tag_max_count"] > 3:
        raise ValueError("posting.tag_max_count must be <= 3.")

    if posting["tag_default"].casefold() == posting["tag_fallback"].casefold():
        raise ValueError("posting.tag_default must differ from posting.tag_fallback.")

    _validate_posting_similarity_groups(posting)


def _validate_optional_posting_tag_pool(posting: dict) -> None:
    """Validate and normalise optional posting.tag_pool in place."""
    if "tag_pool" not in posting:
        return

    raw_pool = posting.get("tag_pool")
    if not isinstance(raw_pool, list):
        raise ValueError("posting.tag_pool must be a list when provided.")

    normalised_pool = []
    for index, raw_tag in enumerate(raw_pool):
        if not isinstance(raw_tag, str):
            raise ValueError(f"posting.tag_pool[{index}] must be a string.")
        text = raw_tag.strip()
        if not text:
            raise ValueError(f"posting.tag_pool[{index}] must not be empty.")
        normalised = f"#{text.lstrip('#')}"
        if normalised == "#":
            raise ValueError(f"posting.tag_pool[{index}] must not be empty.")
        normalised_pool.append(normalised)

    posting["tag_pool"] = normalised_pool


def _validate_joke_request_config(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("follows_and_likes.joke_requests must be an object.")
    prefix = "follows_and_likes.joke_requests"
    raw["enabled"] = _ensure_bool(raw.get("enabled", True), f"{prefix}.enabled")
    raw["phrases"] = _ensure_string_list(
        raw.get("phrases", list(_DEFAULT_JOKE_REQUEST_PHRASES)), f"{prefix}.phrases"
    )
    for field, default, minimum in (
        ("max_replies", 6, 0),
        ("max_replies_per_person", 2, 1),
        ("max_pages", 5, 1),
        ("page_limit", 100, 1),
        ("bootstrap_lookback_seconds", 10800, 1),
    ):
        raw[field] = _ensure_int(
            raw.get(field, default),
            minimum=minimum,
            field_name=f"{prefix}.{field}",
        )
    if raw["page_limit"] > 100:
        raise ValueError(f"{prefix}.page_limit must be <= 100.")
    return raw


def _validate_follow_fellows_config(follow_fellows):
    follow_fellows["per_tag_limit"] = _ensure_int(
        follow_fellows.get("per_tag_limit", 12),
        minimum=1,
        field_name="follow_fellows.per_tag_limit",
    )
    follow_fellows["global_follow_limit"] = _ensure_int(
        follow_fellows.get("global_follow_limit", 150),
        minimum=1,
        field_name="follow_fellows.global_follow_limit",
    )
    if "min_follow_target" in follow_fellows:
        follow_fellows["min_follow_target"] = _ensure_int(
            follow_fellows["min_follow_target"],
            minimum=1,
            field_name="follow_fellows.min_follow_target",
        )
        if follow_fellows["min_follow_target"] > follow_fellows["global_follow_limit"]:
            raise ValueError(
                "follow_fellows.min_follow_target must be <= global_follow_limit."
            )
    follow_fellows["search_limit"] = _ensure_int(
        follow_fellows.get("search_limit", 100),
        minimum=1,
        field_name="follow_fellows.search_limit",
    )
    if follow_fellows["search_limit"] > 100:
        raise ValueError("follow_fellows.search_limit must be <= 100.")

    follow_hashtags = _ensure_string_list(
        follow_fellows.get("hashtags", []), "follow_fellows.hashtags"
    )
    normalised_follow_hashtags = []
    for tag in follow_hashtags:
        normalised_follow_hashtags.append(tag.lstrip("#"))
    follow_fellows["hashtags"] = normalised_follow_hashtags
    return follow_fellows


def _validate_config(payload):
    if not isinstance(payload, dict):
        raise ValueError("Runtime config must be a JSON object.")

    cfg = copy.deepcopy(payload)
    cfg["schema_version"] = _ensure_int(
        cfg.get("schema_version", 1), minimum=1, field_name="schema_version"
    )

    posting = cfg.get("posting", {})
    posting["days_limit"] = _ensure_int(
        posting.get("days_limit", 730), minimum=1, field_name="posting.days_limit"
    )
    posting["max_attempts"] = _ensure_int(
        posting.get("max_attempts", 5), minimum=1, field_name="posting.max_attempts"
    )
    posting["max_post_chars"] = _ensure_int(
        posting.get("max_post_chars", 300),
        minimum=100,
        field_name="posting.max_post_chars",
    )
    posting_hashtags = _ensure_string_list(
        posting.get("hashtags", []), "posting.hashtags"
    )
    for index, hashtag in enumerate(posting_hashtags):
        if not hashtag.startswith("#"):
            raise ValueError(f"posting.hashtags[{index}] must start with '#'.")
    posting["hashtags"] = posting_hashtags
    _validate_optional_posting_tag_pool(posting)

    _validate_posting_tag_config(posting)
    cfg["posting"] = posting

    cfg["follow_fellows"] = _validate_follow_fellows_config(
        cfg.get("follow_fellows", {})
    )

    repost_reviews = cfg.get("repost_reviews", {})
    repost_reviews["max_post_age_days"] = _ensure_int(
        repost_reviews.get("max_post_age_days", 7),
        minimum=1,
        field_name="repost_reviews.max_post_age_days",
    )
    cfg["repost_reviews"] = repost_reviews

    unfollow = cfg.get("unfollow", {})
    unfollow["max_actions"] = _normalise_unfollow_max_actions(
        unfollow.get("max_actions", DERIVED_UNFOLLOW_MAX_ACTIONS)
    )
    unfollow["batch_size"] = _ensure_int(
        unfollow.get("batch_size", 50), minimum=1, field_name="unfollow.batch_size"
    )
    unfollow["batch_pause_seconds"] = _ensure_number(
        unfollow.get("batch_pause_seconds", 60.0),
        minimum=0.0,
        field_name="unfollow.batch_pause_seconds",
    )
    unfollow["default_ignorable_handles"] = _ensure_string_list(
        unfollow.get("default_ignorable_handles", []),
        "unfollow.default_ignorable_handles",
    )
    unfollow["default_ignorable_dids"] = _normalise_protected_dids(
        unfollow.get("default_ignorable_dids", [])
    )
    cfg["unfollow"] = unfollow

    follows_and_likes = cfg.get("follows_and_likes", {})
    follows_and_likes["like_max_pages"] = _ensure_int(
        follows_and_likes.get("like_max_pages", 5),
        minimum=1,
        field_name="follows_and_likes.like_max_pages",
    )
    follows_and_likes["like_page_limit"] = _ensure_int(
        follows_and_likes.get("like_page_limit", 100),
        minimum=1,
        field_name="follows_and_likes.like_page_limit",
    )
    if follows_and_likes["like_page_limit"] > 100:
        raise ValueError("follows_and_likes.like_page_limit must be <= 100.")
    follows_and_likes["interaction_follow_max_pages"] = _ensure_int(
        follows_and_likes.get("interaction_follow_max_pages", 5),
        minimum=1,
        field_name="follows_and_likes.interaction_follow_max_pages",
    )
    follows_and_likes["interaction_follow_page_limit"] = _ensure_int(
        follows_and_likes.get("interaction_follow_page_limit", 100),
        minimum=1,
        field_name="follows_and_likes.interaction_follow_page_limit",
    )
    if follows_and_likes["interaction_follow_page_limit"] > 100:
        raise ValueError(
            "follows_and_likes.interaction_follow_page_limit must be <= 100."
        )
    follows_and_likes["joke_requests"] = _validate_joke_request_config(
        follows_and_likes.get("joke_requests", {})
    )
    follows_and_likes["content_follow_max_actions"] = _ensure_int(
        follows_and_likes.get("content_follow_max_actions", 10),
        minimum=1,
        field_name="follows_and_likes.content_follow_max_actions",
    )
    cfg["follows_and_likes"] = follows_and_likes

    reports = cfg.get("reports", {})
    reports["max_pages"] = _ensure_int(
        reports.get("max_pages", 3), minimum=1, field_name="reports.max_pages"
    )
    reports["page_limit"] = _ensure_int(
        reports.get("page_limit", 100), minimum=1, field_name="reports.page_limit"
    )
    if reports["page_limit"] > 100:
        raise ValueError("reports.page_limit must be <= 100.")
    cfg["reports"] = reports

    workflow_schedules = cfg.get("workflow_schedules", {})
    if not isinstance(workflow_schedules, dict):
        raise ValueError("workflow_schedules must be an object.")
    cfg["workflow_schedules"] = {
        str(key).strip(): str(value).strip()
        for key, value in workflow_schedules.items()
        if str(key).strip() and str(value).strip()
    }

    _resolve_unfollow_max_actions(cfg)

    return cfg


def _load_from_file(config_path):
    if not config_path.exists():
        return copy.deepcopy(_DEFAULT_CONFIG)

    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(
            f"Warning: failed to read runtime config at {config_path}: {exc}. "
            "Using built-in defaults."
        )
        return copy.deepcopy(_DEFAULT_CONFIG)

    merged = _deep_merge(_DEFAULT_CONFIG, payload)
    try:
        return _validate_config(merged)
    except ValueError as exc:
        print(
            f"Warning: invalid runtime config at {config_path}: {exc}. "
            "Using built-in defaults."
        )
        return copy.deepcopy(_DEFAULT_CONFIG)


def load_runtime_config(config_path=None, strict=False):
    path = config_path or _CONFIG_PATH
    path = Path(path)

    if not path.exists():
        if strict:
            raise FileNotFoundError(f"Runtime config file not found: {path}")
        return copy.deepcopy(_DEFAULT_CONFIG)

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if strict:
            raise ValueError(f"Failed to read runtime config at {path}: {exc}") from exc
        print(
            f"Warning: failed to read runtime config at {path}: {exc}. "
            "Using built-in defaults."
        )
        return copy.deepcopy(_DEFAULT_CONFIG)

    merged = _deep_merge(_DEFAULT_CONFIG, payload)
    try:
        return _validate_config(merged)
    except ValueError as exc:
        if strict:
            raise ValueError(f"Invalid runtime config at {path}: {exc}") from exc
        print(
            f"Warning: invalid runtime config at {path}: {exc}. "
            "Using built-in defaults."
        )
        return copy.deepcopy(_DEFAULT_CONFIG)


def clear_runtime_config_cache():
    global _cached_runtime_config
    _cached_runtime_config = None


def get_runtime_config():
    global _cached_runtime_config
    if _cached_runtime_config is None:
        _cached_runtime_config = load_runtime_config(strict=False)
    return copy.deepcopy(_cached_runtime_config)


def get_posting_config():
    return get_runtime_config()["posting"]


def _normalise_posting_tag_pool(raw_tags):
    """Normalise a tag list into unique '#'-prefixed hashtags preserving order."""
    pool = []
    seen = set()
    for tag in raw_tags or []:
        normalised = f"#{str(tag).strip().lstrip('#')}"
        if normalised == "#" or normalised in seen:
            continue
        seen.add(normalised)
        pool.append(normalised)
    return pool


def get_posting_tag_runtime_config():
    """
    Return resolved posting-tag settings and source metadata.

    Resolution model:
    - tag_pool uses normalised posting.tag_pool when present and non-empty
    - falls back to normalised follow_fellows.hashtags when present and non-empty
    - otherwise falls back to normalised posting.hashtags
    """
    cfg = get_runtime_config()
    posting = cfg["posting"]
    follow_fellows = cfg.get("follow_fellows", {})

    resolved_pool = _normalise_posting_tag_pool(posting.get("tag_pool", []))
    tag_pool_source = "posting.tag_pool"
    if not resolved_pool:
        resolved_pool = _normalise_posting_tag_pool(follow_fellows.get("hashtags", []))
        tag_pool_source = "follow_fellows.hashtags"
    if not resolved_pool:
        resolved_pool = _normalise_posting_tag_pool(posting.get("hashtags", []))
        tag_pool_source = "posting.hashtags"

    return {
        "tag_pool": resolved_pool,
        "tag_pool_source": tag_pool_source,
        "tag_default": posting["tag_default"],
        "tag_fallback": posting["tag_fallback"],
        "tag_max_count": posting["tag_max_count"],
        "tag_similarity_groups": posting["tag_similarity_groups"],
        "posting_hashtags": posting["hashtags"],
    }


def get_follow_fellows_config():
    return get_runtime_config()["follow_fellows"]


def get_repost_reviews_config():
    return get_runtime_config()["repost_reviews"]


def get_unfollow_config():
    return get_runtime_config()["unfollow"]


def get_follows_and_likes_config():
    return get_runtime_config()["follows_and_likes"]


def get_reports_config():
    return get_runtime_config()["reports"]


def get_workflow_schedule_config():
    return get_runtime_config()["workflow_schedules"]
