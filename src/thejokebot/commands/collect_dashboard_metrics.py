"""Collect aggregate public Bluesky metrics for the static dashboard."""

import json
import os
from collections import Counter
from datetime import datetime, timezone

from thejokebot import state as bot_state
from thejokebot import activity, api_usage
from thejokebot.commands import dashboard_engagement
from thejokebot.commands import api_usage_report
from thejokebot.commands import dashboard_operations
from thejokebot.commands import dashboard_metrics
from thejokebot.commands import dashboard_history
from thejokebot.commands import dashboard_workflows
from thejokebot.runtime import retry_network_call

PUBLIC_API_BASE = dashboard_metrics.PUBLIC_API_BASE
METRICS_FILE = dashboard_history.METRICS_FILE
SCHEMA_VERSION = dashboard_history.SCHEMA_VERSION
MAX_FEED_PAGES = dashboard_metrics.MAX_FEED_PAGES
MAX_FEED_RUNTIME_SECONDS = dashboard_metrics.MAX_FEED_RUNTIME_SECONDS
WORKFLOW_WINDOW_DAYS = dashboard_history.WORKFLOW_WINDOW_DAYS
TOP_POST_LIMIT = dashboard_metrics.TOP_POST_LIMIT
PROVIDER_COMPARISON_MIN_POSTS = dashboard_metrics.PROVIDER_COMPARISON_MIN_POSTS
POSTING_DELIVERY_WINDOWS = dashboard_metrics.POSTING_DELIVERY_WINDOWS
POSTING_SLOT_MATCH_HOURS = dashboard_metrics.POSTING_SLOT_MATCH_HOURS
ENGAGEMENT_FIELDS = dashboard_metrics.ENGAGEMENT_FIELDS


def _request_json(session, method: str, params: dict) -> dict:
    def _request():
        response = session.get(f"{PUBLIC_API_BASE}/{method}", params=params, timeout=30)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"Unexpected {method} response format")
        return payload

    return retry_network_call(_request, description=f"fetching {method}")


def fetch_profile(session, actor: str) -> dict:
    return dashboard_metrics.fetch_profile(session, actor, request_json=_request_json)


def fetch_post(session, uri: str) -> dict:
    return dashboard_metrics.fetch_post(session, uri, request_json=_request_json)


def fetch_original_posts(
    session,
    actor_did: str,
    max_pages: int = MAX_FEED_PAGES,
    max_runtime_seconds: int = MAX_FEED_RUNTIME_SECONDS,
) -> list[dict]:
    return dashboard_metrics.fetch_original_posts(
        session,
        actor_did,
        max_pages=max_pages,
        max_runtime_seconds=max_runtime_seconds,
        request_json=_request_json,
    )


def fetch_workflow_runs(
    session,
    repository: str,
    token: str | None,
    now: datetime,
    max_pages: int = dashboard_workflows.MAX_WORKFLOW_PAGES,
) -> list[dict]:
    return dashboard_workflows.fetch_workflow_runs(
        session,
        repository,
        token,
        now,
        max_pages=max_pages,
        retry_call=retry_network_call,
    )


def fetch_workflow_run_logs(
    session, repository: str, run_id: int, token: str | None, *, attempt: int = 1
) -> str:
    return dashboard_workflows.fetch_workflow_run_logs(
        session,
        repository,
        run_id,
        token,
        attempt=attempt,
        retry_call=retry_network_call,
    )


def collect_workflow_activity(
    session,
    repository: str,
    token: str | None,
    workflow_runs: list[dict],
    existing: dict | None,
    now: datetime,
) -> dict:
    return dashboard_workflows.collect_workflow_activity(
        session,
        repository,
        token,
        workflow_runs,
        existing,
        now,
        fetch_logs=fetch_workflow_run_logs,
    )


def collect_metrics(
    actor: str,
    state: dict,
    existing: dict | None = None,
    session=None,
    now: datetime | None = None,
    workflow_runs: list[dict] | None = None,
    workflow_activity: dict | None = None,
) -> dict:
    return dashboard_metrics.collect_metrics(
        actor,
        state,
        existing=existing,
        session=session,
        now=now,
        workflow_runs=workflow_runs,
        workflow_activity=workflow_activity,
        fetch_profile_call=fetch_profile,
        fetch_post_call=fetch_post,
        fetch_original_posts_call=fetch_original_posts,
    )


def _write_metrics(metrics: dict) -> None:
    dashboard_history._write_json(METRICS_FILE, metrics)


def fetch_failed_steps(
    session, repository: str, run_id: int, attempt: int, token
) -> list[dict]:
    return dashboard_operations.fetch_failed_steps(
        session,
        repository,
        run_id,
        attempt,
        dashboard_workflows._github_headers(token),
        retry_network_call,
    )


def _optional_metrics(metrics, now):
    alerts = metrics["automation"]["alerts"]
    try:
        metrics["api_usage"] = api_usage_report.public_report()
    except ValueError, OSError:
        metrics["api_usage"] = {}
    if not metrics["api_usage"]:
        alerts.append(
            {
                "kind": "monitor_unavailable",
                "level": "attention",
                "workflow": "api_usage_report",
            }
        )
    try:
        ledger = json.loads(activity.LEDGER.read_text())
        events = Counter(
            e["reason"] for e in ledger["events"] if e["at"] > now.timestamp() - 86400
        )
        if ledger.get("active"):
            events["pending"] = 1
        for reason, count in sorted(events.items()):
            alerts.append(
                {
                    "kind": "writer_activity",
                    "level": "attention",
                    "reason": reason,
                    "count": count,
                }
            )
    except ValueError, OSError, KeyError, TypeError:
        alerts.append(
            {
                "kind": "monitor_unavailable",
                "level": "attention",
                "workflow": "writer activity",
            }
        )


def main() -> None:
    actor = os.getenv("BLUESKY_USERNAME", "").strip()
    if not actor:
        raise ValueError("BLUESKY_USERNAME is required to collect dashboard metrics")
    now = datetime.now(timezone.utc)
    session = api_usage.session()
    repository = os.getenv("GITHUB_REPOSITORY", "chris-gillatt/thejokebot").strip()
    workflow_runs = fetch_workflow_runs(
        session,
        repository,
        os.getenv("GITHUB_TOKEN"),
        now,
    )
    history = dashboard_history._load_history_partitions()
    collector_existing = dashboard_history._collector_existing(history, now)
    workflow_runs = dashboard_operations.enrich_runs(
        workflow_runs,
        collector_existing.get("automation_runs", []),
        dashboard_history.TRACKED_WORKFLOWS,
        lambda run_id, attempt: fetch_failed_steps(
            session, repository, run_id, attempt, os.getenv("GITHUB_TOKEN")
        ),
    )
    collector_existing["engagement_checkpoints"] = dashboard_engagement.load(
        dashboard_engagement.STATE_FILE
    )
    workflow_activity = collect_workflow_activity(
        session,
        repository,
        os.getenv("GITHUB_TOKEN"),
        workflow_runs,
        collector_existing,
        now,
    )
    metrics = collect_metrics(
        actor,
        bot_state.load_state(required=("posting", "social", "moderation")),
        collector_existing,
        session=session,
        now=now,
        workflow_runs=workflow_runs,
        workflow_activity=workflow_activity,
    )
    _optional_metrics(metrics, now)
    if metrics["api_usage"].get("warnings"):
        metrics["automation"]["alerts"].append(
            {
                "kind": "api_usage",
                "level": "attention",
                "count": len(metrics["api_usage"]["warnings"]),
            }
        )
    history = dashboard_history._merge_history_partitions(
        history, dashboard_history._history_from_collection(metrics, workflow_runs)
    )
    dashboard_history._write_history(history, now, workflow_activity)
    dashboard_history._write_json(
        dashboard_engagement.STATE_FILE, metrics["engagement_checkpoints"]
    )
    _write_metrics(dashboard_history._compact_metrics(metrics, now))
    print(
        f"Dashboard metrics updated for @{metrics['account']['handle']} "
        f"at {metrics['generated_at']}."
    )


if __name__ == "__main__":
    main()
