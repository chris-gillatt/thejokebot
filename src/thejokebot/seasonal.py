"""Deterministic seasonal classification for local editorial review."""

import hashlib
import re
from dataclasses import dataclass


def review_id(normalised: str) -> str:
    """Identify a sanitised duplicate key without copying joke text into rules."""
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def _items(values: list) -> list:
    if not isinstance(values, list):
        raise ValueError("Expected a list")
    return values


def _ids(values: list) -> set[str]:
    ids = set(_items(values))
    if len(ids) != len(values) or any(not re.fullmatch("[0-9a-f]{64}", x) for x in ids):
        raise ValueError("Expected unique review IDs")
    return ids


def _phrase(term: str) -> re.Pattern:
    if not isinstance(term, str) or not term.strip():
        raise ValueError("Expected a non-empty literal")
    words = r"\s+".join(re.escape(word) for word in term.split())
    return re.compile(rf"(?<!\w){words}(?!\w)", re.IGNORECASE)


def _combination(terms: list) -> list[re.Pattern]:
    patterns = [_phrase(term) for term in _items(terms)]
    if len({p.pattern.casefold() for p in patterns}) < 2:
        raise ValueError("A combination needs at least two distinct phrases")
    return patterns


def _groups(groups: list) -> dict[str, str]:
    membership = {}
    for group in _items(groups):
        members = _ids(group)
        if len(members) < 2 or members.intersection(membership):
            raise ValueError("Expected disjoint groups of at least two variants")
        membership.update(dict.fromkeys(members, min(members)))
    return membership


@dataclass
class Category:
    keywords: list[re.Pattern]
    combinations: list[list[re.Pattern]]
    include: set[str]
    exclude: set[str]
    variants: dict[str, str]

    def matches(self, key: str, text: str) -> bool:
        if key in self.exclude:
            return False
        return (
            key in self.include
            or any(pattern.search(text) for pattern in self.keywords)
            or any(all(p.search(text) for p in group) for group in self.combinations)
        )

    def idea(self, key: str) -> str:
        return self.variants.get(key, key)


def _category(rule: dict) -> Category:
    if not isinstance(rule, dict) or rule.keys() - {
        "keywords",
        "combinations",
        "include",
        "exclude",
        "variant_groups",
    }:
        raise ValueError("Unexpected seasonal rule")
    category = Category(
        [_phrase(x) for x in _items(rule.get("keywords", []))],
        [_combination(g) for g in _items(rule.get("combinations", []))],
        _ids(rule.get("include", [])),
        _ids(rule.get("exclude", [])),
        _groups(rule.get("variant_groups", [])),
    )
    if not (category.keywords or category.combinations or category.include):
        raise ValueError("Missing seasonal matching rules")
    if category.include & category.exclude:
        raise ValueError("An ID cannot be both included and excluded")
    return category


def compile_rules(events: dict) -> dict[str, Category]:
    """Compile literal phrases once per review. Multiple categories may match."""
    if not isinstance(events, dict) or not events:
        raise ValueError("Expected seasonal categories")
    if any(not re.fullmatch("[a-z][a-z0-9_-]{0,47}", name) for name in events):
        raise ValueError("Invalid event name")
    return {name: _category(rule) for name, rule in events.items()}
