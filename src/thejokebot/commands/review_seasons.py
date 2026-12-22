"""Review seasonal categories locally. Only aggregate counts leave memory."""

import argparse
import base64
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path

from thejokebot.commands import post_joke
from thejokebot.paths import PROJECT_ROOT
from thejokebot.seasonal import Category, compile_rules, review_id

RULES = PROJECT_ROOT / "resources/jokebot_seasonal.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _decode(encoded: str) -> tuple[str, str]:
    text = post_joke.sanitise_joke_text(
        base64.b64decode(encoded, validate=True).decode()
    )
    key = post_joke._normalise_joke_for_deduplication(text)
    if not key:
        raise ValueError("Empty joke")
    return review_id(key), text


@dataclass
class Inventory:
    texts: dict[str, set[str]] = field(default_factory=dict)
    latest: dict[str, int] = field(default_factory=dict)
    bundled: set[str] = field(default_factory=set)
    blocked: set[str] = field(default_factory=set)

    def add(self, encoded: str) -> str:
        key, text = _decode(encoded)
        self.texts.setdefault(key, set()).add(text)
        return key


def load_inventory(root: Path) -> Inventory:
    reports = _read(root / "state/moderation_state.json")["reports"]
    deleted = set(reports["deleted_post_uris"])
    pending = reports["resolution"]["pending"]
    denied = _read(root / "resources/jokebot_denylist.json")["jokes"]
    inventory = Inventory()
    for row in denied + list(reports["pending_proposals"].values()):
        inventory.blocked.add(_decode(row["b64"])[0])
    for row in _read(root / "state/posting_state.json")["posted_jokes"]:
        key = inventory.add(row["b64"])
        ts = row["ts"]
        if type(ts) is not int or ts <= 0:
            raise ValueError("Invalid posting timestamp")
        inventory.latest[key] = max(inventory.latest.get(key, 0), ts)
        uri = row.get("post_uri")
        if uri and (
            uri in deleted or hashlib.sha256(uri.encode()).hexdigest() in pending
        ):
            inventory.blocked.add(key)
    for encoded in _read(root / "resources/jokebot_jokebook.json")["jokes"]:
        inventory.bundled.add(inventory.add(encoded))
    return inventory


def _matches(inventory: Inventory, rule: Category) -> set[str]:
    blocked = {rule.idea(k) for k in inventory.blocked}
    return {
        key
        for key, texts in inventory.texts.items()
        if rule.idea(key) not in blocked and any(rule.matches(key, t) for t in texts)
    }


def _counts(
    inventory: Inventory, rule: Category, matches: set[str], cutoff: float
) -> dict:
    # Count recent use across all variants, even those without a seasonal cue.
    recent = {rule.idea(k) for k, t in inventory.latest.items() if t > cutoff}
    published = matches.intersection(inventory.latest)
    ideas = {rule.idea(k) for k in published}
    references = rule.include | rule.exclude | rule.variants.keys()
    return {
        "matches": len(matches),
        "history": len(published),
        "bundled": len(matches & inventory.bundled),
        "ideas": len({rule.idea(k) for k in matches}),
        "history_ideas": len(ideas),
        "history_ideas_outside_cooldown": len(ideas - recent),
        "unmatched_rule_ids": len(references - inventory.texts.keys()),
    }


def audit(inventory: Inventory, rules: dict[str, Category], cutoff: float):
    matches = {name: _matches(inventory, rule) for name, rule in rules.items()}
    frequency = Counter(k for keys in matches.values() for k in keys)
    return {
        "overlapping_keys": sum(n > 1 for n in frequency.values()),
        "categories": {
            name: _counts(inventory, rule, matches[name], cutoff)
            for name, rule in rules.items()
        },
    }, matches


def compare(before: dict, after: dict) -> dict:
    changes = {}
    for name in before.keys() | after.keys():
        old, new = before.get(name, set()), after.get(name, set())
        changes[name] = {
            "added": len(new - old),
            "removed": len(old - new),
            "unchanged": len(old & new),
        }
    return changes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, default=RULES)
    parser.add_argument(
        "--compare",
        type=Path,
        help="Alternative rules to evaluate on the same inventory",
    )
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=datetime.now(UTC).date(),
        help="Cooldown reference date at end of day UTC",
    )
    parser.add_argument("--minimum-days", type=int, default=90)
    args = parser.parse_args(argv)
    if args.minimum_days < 1:
        parser.error("Minimum days must be positive")
    end = datetime.combine(args.as_of, time(23, 59, 59), UTC).timestamp()
    cutoff = end - args.minimum_days * 86400
    try:
        inventory = load_inventory(PROJECT_ROOT)
        baseline, original = audit(inventory, compile_rules(_read(args.rules)), cutoff)
        result = {
            "as_of": args.as_of.isoformat(),
            "minimum_days": args.minimum_days,
            "baseline": baseline,
        }
        if args.compare:
            proposed, updated = audit(
                inventory, compile_rules(_read(args.compare)), cutoff
            )
            result.update(proposed=proposed, changes=compare(original, updated))
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        parser.error("Check the seasonal rules, joke collections and moderation files")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
