"""Rolling allowances for workflows holding the Bluesky writer lock."""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

LEDGER = Path("state/operations.json")
USAGE = Path(".agent-tmp/action-usage.json")
DAY = 86400
# Allow normal scheduler drift between corresponding four-hour slots.
POSTING_WINDOW = DAY - 15 * 60
DAILY = {"follow": 200, "like": 40, "reply": 12, "acknowledge": 24}
BATCH = {
    "bluesky_follows_and_likes": {"follow": 20, "like": 10, "reply": 6},
    "bluesky_follow_fellows": {"follow": 161},
    "bluesky_process_reports": {"acknowledge": 6},
}
# Age at acquisition, minimum spacing, in seconds. Never expire monthly maintenance.
WINDOWS = {
    "bluesky_post_joke": (7200, 10800),
    "bluesky_follows_and_likes": (5400, 5400),
    "bluesky_follow_fellows": (21600, DAY),
    "bluesky_process_reports": (14400, 7200),
}


def decision(workflow, now, created, history, posts):
    age, spacing = WINDOWS.get(workflow, (0, 0))
    if age and now - created >= age:
        return "expired"
    previous = [item["at"] for item in history if item["workflow"] == workflow]
    if workflow == "bluesky_unfollow":
        month = datetime.fromtimestamp(now, timezone.utc).replace(
            day=1, hour=0, minute=0, second=0
        )
        if created < month.timestamp() or any(t >= month.timestamp() for t in previous):
            return "monthly limit"
    if workflow == "bluesky_post_joke":
        if sum(ts > now - POSTING_WINDOW for ts in posts) >= 6:
            return "daily limit"
        previous.extend(posts)
    if spacing and previous and now - max(previous) < spacing:
        return "spacing"
    return None


def allowances(workflow, history, now):
    result = {}
    for name, cap in BATCH.get(workflow, {}).items():
        spent = sum(
            entry["counts"].get(name, 0)
            for entry in history
            if entry.get("charged_at", entry["at"]) > now - DAY
        )
        result[name] = min(cap, max(0, DAILY[name] - spent))
    return result


def enabled():
    return os.getenv("TJB_GUARDED") == "true"


def take(name, requested=1):
    """Charge before acting. Only a committed finish releases unused capacity."""
    if not enabled():
        return requested
    usage = json.loads(USAGE.read_text())
    granted = min(requested, usage["remaining"][name])
    usage["remaining"][name] -= granted
    if granted < requested:
        usage["deferred"] = True
        print(f"Activity limit reached for {name}. Deferring further work.")
    USAGE.write_text(json.dumps(usage))
    return granted


def checkpoint(*domains):
    subprocess.run(  # NOSONAR -- fixed script and state domains, no shell.
        [
            sys.executable,
            "scripts/persist_workflow_state.py",
            "--commit-message",
            "chore(social): reserve account actions",
            *[f"state/{domain}_state.json" for domain in domains],
        ],
        check=True,
    )


def observe_providers(candidates):
    """Pass counts to the isolated health step without exposing candidate content."""
    if not enabled():
        return
    observed = {
        item["name"]: bool(item["counts"]["candidates"])
        for item in candidates
        if item["counts"]["fetches"]
    }
    try:
        Path(".agent-tmp/providers.json").write_text(json.dumps(observed))
    except OSError:
        print("Provider observations unavailable for this run.")


def event(ledger, now, workflow, reason):
    print(f"Writer control: {workflow} {reason}")
    ledger["events"].append({"at": now, "workflow": workflow, "reason": reason})
