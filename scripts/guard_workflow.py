"""Run under the shared writer lock, after checkout and before account access."""

import json
import os
import time
from datetime import datetime
from pathlib import Path

from scripts.persist_workflow_state import persist
from thejokebot import activity, recovery, state


def reserve(ledger, active, now, created):
    workflow = active["workflow"]
    history = ledger["history"]
    posts = []
    if workflow == "bluesky_post_joke":
        posting = state.load_state(required="posting")
        posts = [post["ts"] for post in posting["posted_jokes"]]
        if pending := posting["posting"].get("pending"):
            posts.append(int(datetime.fromisoformat(pending["created_at"]).timestamp()))
    reason = activity.decision(workflow, now, created, history, posts)
    if reason:
        activity.event(ledger, now, workflow, reason)
        return False
    counts = activity.allowances(workflow, history, now)
    history.append({"workflow": workflow, "at": now, "counts": counts})
    ledger["active"] = active
    activity.USAGE.parent.mkdir(parents=True, exist_ok=True)
    activity.USAGE.write_text(json.dumps({"remaining": counts, "deferred": False}))
    return True


def prepare(active, now, created):
    ledger = json.loads(activity.LEDGER.read_text())
    ledger["events"] = [e for e in ledger["events"] if e["at"] > now - activity.DAY]
    ledger["history"] = [
        e for e in ledger["history"] if e["at"] > now - 32 * activity.DAY
    ]
    paths = [str(activity.LEDGER)]
    previous = ledger.pop("active", None)
    if previous:
        # Until a runner reports usage, reserve the entire batch through its last
        # possible action. This writer holds the lock, so the previous one has ended.
        if ledger["history"] and ledger["history"][-1]["counts"]:
            ledger["history"][-1]["charged_at"] = now
        restored = recovery.restore(previous)
        paths.extend(restored)
        activity.event(
            ledger,
            now,
            previous["workflow"],
            "recovered" if restored else "interrupted",
        )
    allowed = reserve(ledger, active, now, created)
    activity.LEDGER.write_text(json.dumps(ledger, indent=2) + "\n")
    persist(
        paths,
        commit_message="chore(operations): reconcile and reserve writer capacity",
        branch="main",
    )
    return allowed


def main():
    if os.environ["GITHUB_REF"] != "refs/heads/main":
        raise ValueError("Account writers require main")
    active = {
        "workflow": os.environ["GITHUB_WORKFLOW"],
        "run": os.environ["GITHUB_RUN_ID"],
        "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "sha": os.environ["GITHUB_SHA"],
    }
    now = int(time.time())
    created = now
    if os.environ["GITHUB_EVENT_NAME"] == "schedule":
        run = json.loads(recovery.actions_api(f"runs/{active['run']}"))
        created = int(datetime.fromisoformat(run["created_at"]).timestamp())
    if prepare(active, now, created):
        with Path(os.environ["GITHUB_ENV"]).open("a") as output:
            print("TJB_GUARDED=true", file=output)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            print("allowed=true", file=output)


if __name__ == "__main__":
    main()
