"""Recover checkpoint sections from the preceding trusted writer attempt."""

import hashlib
import io
import json
import os
import subprocess
import time
import zipfile
from pathlib import Path

from thejokebot import activity, state

BUNDLE = Path(".agent-tmp/recovery.json")
MAX_BYTES = 16 * 1024 * 1024
# Only sections already published by the regular state writers. Exclude provider errors.
SECTIONS = {
    "posting": {"posting", "posted_jokes"},
    "social": {
        "follow_tracking",
        "follow_grace",
        "follow_fellows",
        "unfollow_history",
        "liked_replies",
        "joke_requests",
        "starter_pack_acknowledgements",
        "repost_reviews",
    },
    "moderation": {"reports"},
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _validate(domain, payload):
    state._merge_domain_payload(state._default_state(), domain, payload)


def stage(active, paths):
    BUNDLE.unlink(missing_ok=True)
    changes = {}
    for domain, allowed in SECTIONS.items():
        path = f"state/{domain}_state.json"
        if path not in paths:
            continue
        before = json.loads(subprocess.check_output(["git", "show", f"HEAD:{path}"]))
        after = json.loads(Path(path).read_text())
        _validate(domain, after)
        for section in sorted(allowed):
            if before[section] != after[section]:
                changes.setdefault(domain, {})[section] = {
                    "base": digest(before[section]),
                    "checksum": digest(after[section]),
                    "value": after[section],
                }
    if changes:
        content = json.dumps({"attempt": active, "changes": changes})
        if len(content) > MAX_BYTES:
            raise ValueError("Recovery data exceeds the archive limit")
        BUNDLE.write_text(content)


def actions_api(path):
    repo = os.environ["GITHUB_REPOSITORY"]
    return subprocess.check_output(
        ["gh", "api", "--allow-escape-sequences", f"repos/{repo}/actions/{path}"]
    )


def _download(active):
    run = active["run"]
    attempt = active["attempt"]
    route = f"runs/{run}"
    result = json.loads(
        actions_api(f"{route}/artifacts?name=checkpoint-{run}-{attempt}")
    )
    if not result["total_count"]:
        return None
    matches = [
        item
        for item in result["artifacts"]
        if item["name"] == f"checkpoint-{run}-{attempt}"
    ]
    if not matches:
        return None
    (artifact,) = matches
    if artifact["expired"]:
        return None
    source = json.loads(actions_api(f"{route}/attempts/{attempt}"))
    if (
        source["head_branch"] != "main"
        or source["head_sha"] != active["sha"]
        or source["path"] != f".github/workflows/{active['workflow']}.yml"
        or source["head_repository"]["full_name"] != os.environ["GITHUB_REPOSITORY"]
        or artifact["size_in_bytes"] > MAX_BYTES
    ):
        raise ValueError("Unexpected checkpoint provenance")
    raw = actions_api(f"artifacts/{artifact['id']}/zip")
    if artifact["digest"] != "sha256:" + hashlib.sha256(raw).hexdigest():
        raise ValueError("Checkpoint archive checksum mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        (info,) = archive.infolist()
        if info.filename != "recovery.json" or info.file_size > MAX_BYTES:
            raise ValueError("Unexpected recovery archive")
        return json.loads(archive.read(info))


def _merge(domain, sections):
    path = Path(f"state/{domain}_state.json")
    payload = json.loads(path.read_text())
    for key, change in sections.items():
        if key not in SECTIONS[domain] or digest(change["value"]) != change["checksum"]:
            raise ValueError("Invalid checkpoint section")
        if digest(payload[key]) not in (change["base"], change["checksum"]):
            raise ValueError("Checkpoint diverged from current state")
        payload[key] = change["value"]
    _validate(domain, payload)
    return path, payload


def restore(active):
    bundle = _download(active)
    if bundle is None:
        return []
    if (
        bundle.get("attempt") != active
        or not bundle["changes"].keys() <= SECTIONS.keys()
    ):
        raise ValueError("Unexpected recovery manifest")
    updates = dict(
        _merge(domain, sections) for domain, sections in bundle["changes"].items()
    )
    for path, payload in updates.items():
        path.write_text(json.dumps(payload, indent=2) + "\n")
    return [str(path) for path in updates]


def stage_checkpoint(paths):
    ledger = json.loads(activity.LEDGER.read_text())
    stage(ledger["active"], paths)


def finish(paths):
    ledger = json.loads(activity.LEDGER.read_text())
    active = ledger.pop("active")
    if (
        active["run"] != os.environ["GITHUB_RUN_ID"]
        or active["attempt"] != os.environ["GITHUB_RUN_ATTEMPT"]
    ):
        raise ValueError("Writer reservation changed")
    usage = json.loads(activity.USAGE.read_text())
    entry = ledger["history"][-1]
    for key, remaining in usage["remaining"].items():
        entry["counts"][key] -= remaining
    now = int(time.time())
    if usage["deferred"]:
        activity.event(ledger, now, active["workflow"], "deferred")
    if entry["counts"]:
        entry["at"] = now
    stage(active, paths)
    activity.LEDGER.write_text(json.dumps(ledger, indent=2) + "\n")
    paths.append(str(activity.LEDGER))
