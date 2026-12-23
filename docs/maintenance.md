# Maintenance record

## Dependency check

Last completed broad check **7 December 2026** (Asia/Singapore). The audit
covered the Python manifest, lockfile and validation tools, Pyright and Chart.js,
and all 11 first-party Action repositories. The Python lock now uses idna 3.21
and regex 2026.12.6. The dashboard uses Chart.js 4.6.3. The npm manifest,
validation tool pins and Action SHAs needed no update.
[Python lockfile](../requirements.lock) · [Chart.js release](https://github.com/chartjs/Chart.js/releases/tag/v4.6.3)

The maintainer has deferred the routine review over Christmas. The implementing
agent owns the next check at the first non-documentation task on or after
**5 January 2027** (Asia/Singapore). Use the
[dependency-check skill](../.github/skills/dependency-check/SKILL.md) to update
this record after a completed check.

## Dependency and compatibility exceptions

| Exception | Reason and scope | Owner and review trigger |
|---|---|---|
| HTTPX 0.28.1 (latest 0.29.0), cryptography 50.0.2 (latest 51.0.1) and libipld 3.5.0 (latest 4.1.0) | The current Python Bluesky SDK requires HTTPX below 0.29, cryptography below 51 and libipld below 4. [SDK dependency metadata](https://pypi.org/pypi/atproto/0.0.75/json) | Implementing agent, when a stable SDK release relaxes the bounds or at the 5 January 2027 check. |
| actionlint 1.7.12, also the latest stable version at the 2 December check | Its parser rejects GitHub Actions' concurrency queue syntax. The [lint wrapper](../scripts/lint_action_workflows.py) accepts only the exact diagnostic on TJB's shared group with `queue: max` and `cancel-in-progress: false`. Other actionlint and ShellCheck diagnostics fail. The local and Docker paths use the same rule. [Upstream issue](https://github.com/rhysd/actionlint/issues/657) · [Support PR](https://github.com/rhysd/actionlint/pull/654) | Implementing agent, at the next tooling update or once a stable release supports queues. |
| GitHub REST `2022-11-28` in the shared workflow-log reader | The [API usage reporter](../src/thejokebot/commands/api_usage_report.py) uses `2026-03-10` for its metadata requests. The [shared log reader](../src/thejokebot/commands/dashboard_workflows.py) retained its existing version to avoid changing unrelated consumers. | Implementing agent, during the next REST API version migration and before the older version's 10 March 2028 retirement. |

The [operations guide](operations.md#local-setup-and-validation) records the
Python 3.15 runtime and the Python 3.14 source baseline. See the
[log-review register](log-review-register.md) for upstream warning and access
decisions with their own review triggers.

## CodeQL observations

Local preflight requires a successful Python security and quality scan with
zero findings at every severity. The [report check](../scripts/check_codeql_results.py)
rejects missing, malformed and failed analyses. Investigate new results in
`.agent-tmp/codeql-local/results.sarif` before pushing.

The [original triage](https://github.com/chris-gillatt/thejokebot/commit/88a5bc86)
documented two scanner limitations. The 23 December 2026 maintenance change
addresses those and the later timestamp observation without suppressing queries.

| Previous finding | Resolution |
|---|---|
| `py/file-not-closed` in [state locks](../src/thejokebot/state_store.py) | Each lock owns its file in a `with` block. The stack unwinds locks in reverse order, including on acquisition, consumer or unlock failure. |
| `py/exit-from-finally` in the [posting checkpoint](../src/thejokebot/commands/post_joke.py) | Bind the update arguments with `partial`. The checkpoint still runs before the original posting exception propagates. |
| `py/empty-except` in [starter-pack attribution](../src/thejokebot/commands/starter_pack_attribution.py) | An unreliable creation time leaves follow order unknown. The observation still counts on its indexed date. |

## Seasonal category review

Use the [seasonal category review skill](../.github/skills/seasonal-category-review/SKILL.md)
when adding an event, adjusting its rules or checking supply before a season.
The review is read-only and local. It needs no provider or Bluesky credentials.
Run it from the repository root with the editable package installed.

```sh
.venv/bin/python -m thejokebot.commands.review_seasons
.venv/bin/python -m thejokebot.commands.review_seasons --as-of 2026-12-22 --minimum-days 90
```

Use `--compare < .agent-tmp/proposed-seasons.json` to supply proposed rules
via standard input. Both rule sets see the same posting history, bundled
jokebook and moderation snapshot. The date sets the cooldown reference at
23:59:59 UTC, defaulting to today. It does not reconstruct historical state.
The 90-day preview does not change the live 730-day duplicate check.

### Editing rules

[Seasonal rules](../resources/jokebot_seasonal.json) map stable lower-case
event names to matching criteria. An event needs at least one keyword,
combination or explicit inclusion. No image, calendar or probability is
required. For example, a scratch file could contain the following rule.

```json
{
  "halloween": {
    "keywords": ["Halloween", "trick or treat"],
    "combinations": [["pumpkin", "carving"]]
  }
}
```

- Each keyword is a case-insensitive literal word or phrase. Spaces accept
  variable whitespace. Each combination requires all its phrases in any order.
  Matching any keyword or complete combination is sufficient.
- `include` and `exclude` are optional lists of reviewed IDs. Exclusion
  overrides textual matches. An ID cannot appear on both lists.
- `variant_groups` contains disjoint lists of at least two IDs for the same
  idea within an event. Grouping affects moderation and recent use even if
  one version has no seasonal words. Grouping alone never creates a match.
- For a privately reviewed entry, use `review_seasons._decode(encoded)[0]`
  in a local Python session with `from thejokebot.commands import review_seasons`.
  Supply the encoded field directly from the local record. The ID is SHA-256
  of the UTF-8 duplicate key after posting text sanitisation. It is a stable
  reference, not a confidentiality measure. Keep joke bodies out of rule files.

### Interpreting the report

Counts use unique sanitised keys. History and bundled matches can overlap.
`ideas` collapses reviewed variants across both sources. The history cooldown
count considers the latest receipt across the group, including unmatched
variants. Exactly the minimum age qualifies. `overlapping_keys` counts matches
in multiple events. Unmatched rule IDs are absent from both input collections.
A rule comparison counts added, removed and unchanged keys for each event.

The audit excludes known denylist entries, deleted receipts, pending proposals
and receipts linked to pending report resolution, including grouped variants.
It cannot establish live moderation status or publication eligibility.
Classification never triggers a post, a seasonal hashtag or a profile change.
