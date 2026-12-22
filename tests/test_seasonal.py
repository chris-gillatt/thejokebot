"""Synthetic examples for the offline seasonal review."""

import base64
import hashlib
import json
from io import StringIO

import pytest

from thejokebot.commands import review_seasons as review
from thejokebot.seasonal import compile_rules, review_id


def encode(text):
    return base64.b64encode(text.encode()).decode()


FIRST = review_id("santa")
SECOND = review_id("helper")


def test_literal_phrases_combinations_and_reviewed_exceptions():
    rules = compile_rules(
        {
            "winter": {
                "keywords": ["snow", "Jingle bells", "a.b"],
                "combinations": [["elf", "north pole"]],
                "include": [FIRST],
                "exclude": [SECOND],
            }
        }
    )
    rule = rules["winter"]
    assert rule.matches(FIRST, "Santa")
    assert not rule.matches(SECOND, "snow")
    for body in ("Snow!", "JINGLE\n bells", "a.b", "North Pole with an elf"):
        assert rule.matches("other", body)
    for body in ("snowman", "axb", "elf", "north pole", "shelf near north pole"):
        assert not rule.matches("other", body)


@pytest.mark.parametrize(
    "rules",
    [
        {},
        {"Bad name": {}},
        {"x": {"keyword": ["elf"]}},
        {"x": {"keywords": "elf"}},
        {"x": {"keywords": [" "]}},
        {"x": {"combinations": [["elf", "ELF"]]}},
        {"x": {"include": ["not an ID"]}},
        {"x": {}},
        {"x": {"include": [FIRST], "exclude": [FIRST]}},
        {"x": {"variant_groups": [[FIRST, SECOND], [FIRST, review_id("third")]]}},
    ],
)
def test_invalid_rules(rules):
    with pytest.raises(ValueError):
        compile_rules(rules)


def test_actual_resource_compiles_and_matches_christmas():
    christmas = compile_rules(json.loads(review.RULES.read_text()))["christmas"]
    assert christmas.matches(FIRST, "Santa")
    assert not christmas.matches("other", "Santaland")


def test_latest_use_across_variants_including_unmatched_bodies():
    inv = review.Inventory()
    assert inv.add(encode("Santa&#33;")) == inv.add(encode("SANTA")) == FIRST
    inv.add(encode("helper"))
    inv.latest = {FIRST: 50, SECOND: 100}
    rules = compile_rules(
        {"winter": {"keywords": ["santa"], "variant_groups": [[FIRST, SECOND]]}}
    )
    for cutoff, expected in ((99, 0), (100, 1)):
        stats, keys = review.audit(inv, rules, cutoff)
        assert keys["winter"] == {FIRST}
        assert (
            stats["categories"]["winter"]["history_ideas_outside_cooldown"] == expected
        )
    inv.blocked.add(SECOND)
    assert review.audit(inv, rules, 100)[1]["winter"] == set()


def save(path, data):
    path.write_text(json.dumps(data))


def test_local_comparison_is_repeatable_and_aggregate_only(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(review, "PROJECT_ROOT", tmp_path)
    resources = tmp_path / "resources"
    state = tmp_path / "state"
    resources.mkdir()
    state.mkdir()
    save(
        resources / "jokebot_jokebook.json",
        {"jokes": [encode("Santa"), encode("Santa snow"), encode("Santa removed")]},
    )
    save(
        resources / "jokebot_denylist.json",
        {"jokes": [{"b64": encode("Santa blocked!")}]},
    )
    save(
        state / "moderation_state.json",
        {
            "reports": {
                "deleted_post_uris": ["removed"],
                "pending_proposals": {"one": {"b64": encode("Santa pending")}},
                "resolution": {"pending": {hashlib.sha256(b"reported").hexdigest(): 1}},
            }
        },
    )
    rows = [
        {"ts": 1, "post_uri": name, "b64": encode("Santa " + name)}
        for name in ["blocked", "removed", "pending", "reported", "secret"]
    ]
    rows.insert(0, {"ts": 1797897600, "b64": encode("SANTA SECRET!")})
    save(state / "posting_state.json", {"posted_jokes": rows})
    save(
        tmp_path / "old.json",
        {"winter": {"keywords": ["santa"]}, "gone": {"keywords": ["snow"]}},
    )
    save(
        tmp_path / "new.json",
        {
            "winter": {"keywords": ["snow"], "include": [review_id("missing")]},
            "new": {"keywords": ["snow"]},
        },
    )
    monkeypatch.setattr(review, "RULES", tmp_path / "old.json")
    args = ["--as-of", "2026-12-22", "--compare"]
    proposal = (tmp_path / "new.json").read_text()
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    monkeypatch.setattr(review.sys, "stdin", StringIO(proposal))
    review.main(args)
    output = capsys.readouterr().out
    monkeypatch.setattr(review.sys, "stdin", StringIO(proposal))
    review.main(args)
    assert capsys.readouterr().out == output
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    assert "secret" not in output.lower() and encode("Santa") not in output
    assert FIRST not in output
    result = json.loads(output)
    assert result["baseline"]["categories"]["winter"] == {
        "matches": 3,
        "history": 1,
        "bundled": 2,
        "ideas": 3,
        "history_ideas": 1,
        "history_ideas_outside_cooldown": 0,
        "unmatched_rule_ids": 0,
    }
    assert result["proposed"]["overlapping_keys"] == 1
    assert result["proposed"]["categories"]["winter"]["unmatched_rule_ids"] == 1
    assert result["changes"]["winter"] == {"added": 0, "removed": 2, "unchanged": 1}
    assert (
        result["changes"]["new"]["added"] == result["changes"]["gone"]["removed"] == 1
    )


@pytest.mark.parametrize("args", [["--minimum-days", "0"], []])
def test_invalid_review_has_no_partial_output(args, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(review, "PROJECT_ROOT", tmp_path)
    with pytest.raises(SystemExit) as error:
        review.main(args)
    assert error.value.code == 2
    assert not capsys.readouterr().out


@pytest.mark.parametrize("encoded", ["***", encode("!!!")])
def test_corrupt_or_empty_jokes_stop_the_review(encoded):
    with pytest.raises(ValueError):
        review.Inventory().add(encoded)
