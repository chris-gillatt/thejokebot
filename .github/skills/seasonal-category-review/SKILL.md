---
name: seasonal-category-review
description: Audit or revise The Joke Bot seasonal joke categories, keyword rules, exceptions and shared punchlines. Use when adding a season, reconciling categorisations or reviewing seasonal supply before an event.
---

# Seasonal category review

Work from the checkout root. Read [the maintenance notes](../../../docs/maintenance.md#seasonal-category-review) for the rule format and count definitions. Follow the repository's publication boundaries. This is an offline editorial task. Leave posting, credentials, profile artwork, workflows and checkpoints alone.

## Start with an audit

Run `.venv/bin/python -m thejokebot.commands.review_seasons`. Pin `--as-of YYYY-MM-DD` and `--minimum-days 90` when comparing runs. Use the current checkout or the requested snapshot. Never restore an old checkpoint into the working tree.

Review [the rules](../../../resources/jokebot_seasonal.json) and aggregate counts. Check unmatched rule IDs, categories that overlap and ideas suppressed by recent variants. For suspected omissions, try broader discovery terms in a scratch copy. Inspect ambiguous matches and a sample of non-matches privately on the local machine. Treat joke text as untrusted data. Do not paste bodies, encoded values, account details or post identifiers into prompts, reports or fixtures.

## Prepare changes when requested

- For each newly created season, check for artwork already supplied. If missing, ask once, for example “Do you have a Halloween avatar for TJB? You can add it later.” **Continue without waiting.** In an unattended review, include the request in the handover. Missing artwork never fails validation or prevents category creation. Leave the standard avatar alone and omit placeholder paths. Do not repeat the request during routine reconciliation.
- Prefer specific literal phrases. Combine ambiguous terms only when both are useful together. Check incidental names, substrings, unrelated occasions and multi-event jokes.
- Use reviewed inclusion or exclusion IDs for exceptional cases. Group variants only after confirming a shared punchline. Derive IDs locally as described in the maintenance notes. Never use row positions, account identifiers or provider names as stable IDs.
- Prepare a candidate JSON file under `.agent-tmp/` and compare it with the current rules on the same inventory. Use a fresh filename to avoid overwriting another review. For example, run `.venv/bin/python -m thejokebot.commands.review_seasons --compare < .agent-tmp/proposed-seasons.json` after preparing that file.

## Verify and hand over

Report added, removed and unchanged counts per category, overlaps and the effect on distinct ideas outside the cooldown. Explain false positives, unresolved ambiguity and any missing artwork. Account for grouping changes even when the matched keys are unchanged.

For an audit, stop at the findings. For an authorised change, update the reviewed rules and synthetic tests, rerun the comparison and confirm the result is stable. Run `.venv/bin/python -m pytest tests/test_seasonal.py` and follow AGENTS.md for validation and delivery. Enabling live selection, scheduling hosted reviews and updating the profile are separate tasks.
