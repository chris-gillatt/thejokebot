# Runner-log review register

This is the decision record for recurring log observations. Read it before
presenting findings or proposing fixes. Decisions below were recorded on
15 November 2026 from the maintainer's discussion and the completed reviews;
they are not a fresh audit of upstream releases.

Accepted observations remain visible in the original logs. This register does
not disable checks, suppress messages, establish that unknown activity was zero,
or accept unrelated warnings from the same tool.

## How to use the register

Match the workflow, source, message and surrounding behaviour, not just a keyword.
Each entry records its disposition, reason, evidence, owner and review trigger.

- **Expected behaviour:** omit unchanged occurrences from the main findings and
  improvement backlog. Mention them only when they explain another finding.
- **Waiting for upstream:** keep a concise watch item with the upstream link and
  review trigger. Do not repeatedly propose the unavailable fix or suppress the
  warning. Check any announced deadline before claiming future compatibility.
- **Accepted access limitation:** record the restricted capability and its impact;
  do not repeatedly ask to change access or treat unavailable tooling as a fault
  in the bot. Revisit when access or the required capability changes.
- **Unresolved observation:** preserve uncertainty. Neither a keyword nor a
  successful workflow establishes its cause, harmlessness or security impact.
- **Fixed:** retain the repair reference. A matching observation from a commit
  before the repair is historical; recurrence on code containing the repair needs
  investigation.

Lead reviews with new actionable findings, changed impact, regressions and due
watch items. Summarise unchanged watch items/limitations once in a small section
or link here. Do not reframe expected behaviour as an optimisation opportunity.
Always report material coverage gaps, including capped or unavailable evidence.

Every requested use of the runner-log-review skill must read and update this
register. Maintain a latest-review summary with its timestamp, scope, coverage
and limitations; refresh entry evidence/last-observed dates and record new
observations, changed impact, triggered watch items and verified repairs. Keep
stable LR identifiers and avoid duplicate entries or repeated unchanged prose.
Distinguish not observed in the sample from not assessed or resolved. Invoking
the skill authorises this documentation maintenance and its docs-only delivery.

Do not infer maintainer acceptance for a new observation. Record it as unresolved
or actionable as supported, with an owner and concrete review trigger. Preserve
existing decisions unless the maintainer explicitly changes them; record new
explicit decisions with their date and rationale. Register maintenance does not
authorise fixes, account changes or automatic issue creation. Any security or
operational change outside an entry's scope needs its own assessment.

## Latest review — 23 December 2026, 17:42 UTC

All 50 runs created after the 22 December social failure completed successfully,
including ten social runs. The latest six scheduled jokes had distinct saved
keys and matching public Bluesky post URIs and CIDs. Both social runs since
the fix reported zero failures. The latest report run persisted its checkpoint
and delivery receipts. No active writer or pending follow remained at `e78e8569`.

The seven-day inventory returned 366 runs. All 20 sampled first attempts
had readable logs. Coverage included posting, follows and likes, reports,
dashboard, API usage, repost review, follow fellows, provider health, PR
auto-merge, Ruff, runtime configuration, CodeQL, Python tests, Copilot cloud
agent and Dependabot submodules. Dependabot Actions, npm and pip were omitted.
The excerpt cap omitted 240 matches in tests and 73 in follow fellows.
Earlier attempts, older runs rerun in the window and workflows absent from
the inventory were outside coverage.

LR-001, LR-002 and LR-006 recurred without changed impact. LR-009 and LR-013
showed no new delivery loss. LR-010 received production evidence. LR-012 and
LR-013 explain historical reporting gaps. LR-014 and LR-015 record separate
observations. Other entries were not reassessed.

## LR-001 — Duplicate joke candidates

**Status:** Expected behaviour; explicitly accepted by the maintainer on
15 November 2026. **Owner:** `chris-gillatt`, as bot maintainer.

Providers can return previously used jokes. Rejecting duplicates, trying further
candidates and falling through to another provider is how the bot is designed
to operate. Duplicate counts, provider candidate exhaustion and successful
fall-through are not concerns by themselves. Do not suggest provider rotation,
extra caching or reduced retries merely because duplicates occurred.

Evidence: [posting run 43675281234, attempt 1](https://github.com/chris-gillatt/thejokebot/actions/runs/43675281234)
at `12563cb93e77fe30fd63949e80733ef7148ebcea` rejected ten duplicate candidates
and published from another provider. A later sampled posting run also recovered
through normal fall-through. On 23 December at 16:06 UTC,
[run 51377046502/1](https://github.com/chris-gillatt/thejokebot/actions/runs/51377046502)
published via GroanDeck after rejecting five duplicate candidates.

**Revisit only if:** publication fails after all permitted fallbacks, a duplicate
is actually published, configured attempt/request limits are breached, or a
separate network/provider error appears. Assess that new behaviour, not the
duplicate count alone.

## LR-002 — Pages Action punycode deprecation

**Status:** Waiting for upstream; accepted as a watch item on 15 November 2026.
**Owner:** the implementing agent performing the next dependency check.

`actions/deploy-pages` emits Node `DEP0040` for its bundled use of `punycode`.
The last verified stable version was v5.0.1, pinned at
`368f82528645a54fb793d4d04e342629a3f51346`. The sampled deployment succeeded;
no deployment defect or vulnerability was established from this warning.

Evidence: [deployment job 132727352638](https://github.com/chris-gillatt/thejokebot/actions/runs/43686211254/job/132727352638)
in run 43686211254/1 at `7b22e6c4d4a5988b930fded05c58fb6b9deef0b1`.
On 23 December 2026 the same warning recurred in two successful deployments
at the same pin, [06:40 UTC](https://github.com/chris-gillatt/thejokebot/actions/runs/51267918720/job/158366026691#step:2)
and [12:37 UTC](https://github.com/chris-gillatt/thejokebot/actions/runs/51333742491/job/158587895000#step:2).
Track [actions/deploy-pages#434](https://github.com/actions/deploy-pages/issues/434).
Keep the warning; do not substitute an unreleased Action or disable warnings.

**Review trigger:** the [next dependency check](maintenance.md#dependency-check),
an announced stable upstream fix or an applicable removal deadline, whichever
comes first.
If impact changes or a deployment starts failing, investigate immediately.

## LR-003 — GitHub Copilot review internet access

**Status:** Accepted access limitation, acknowledged by the maintainer on
15 November 2026. **Owner:** `chris-gillatt`.

This concerns GitHub.com Copilot code review in a hosted runner, not local
Copilot or Codex. Its firewall reported blocked access to `api.github.com`.
The available supported configuration API did not expose the firewall allowlist;
no setting was changed. The review completed and posted four findings, which
does not prove unrestricted access or exhaustive review coverage.

Evidence: [review run 43420637746/1](https://github.com/chris-gillatt/thejokebot/actions/runs/43420637746)
at `3a170b3ae4cd950ede58e9374dd3914e4963c6f5`, and its review on
[PR #147](https://github.com/chris-gillatt/thejokebot/pull/147).
The [follow-up on #148](https://github.com/chris-gillatt/thejokebot/issues/148)
records the investigation and remaining maintainer decision.

**Revisit when:** the maintainer changes access policy, a supported configuration
API becomes available, or a review requires live API context and cannot obtain
it. Do not repeatedly propose disabling the firewall or call this a bot fault.

## LR-004 — Copilot exclusion-policy lookup returning 404

**Status:** Unresolved observation; no confirmed adverse impact.
**Owner:** `chris-gillatt`.

The same Copilot run as LR-003 reported an exclusion-policy lookup failure and
continued without exclusions. Neither the configured exclusion policy nor the
reason for the 404 was established. It is not an accepted exclusion bypass and
does not establish that files were exposed. Keep this distinct from the firewall
warning; do not claim that changing the allowlist fixes it.

**Review trigger:** an expected exclusion policy becomes known, policy settings
become accessible, excluded content appears in a review, or the message/impact
changes. Until then, retain the uncertainty without inventing a configuration fix.

## LR-005 — Historical activity and telemetry gaps

**Status:** Known evidence limitation, not assumed zero activity.
**Owner:** the agent performing the next requested log review.

Older failed social runs 43535674399/1 and 42673807093/1 lacked recognised
activity summaries. The first showed an upstream login timeout followed by a
handle-resolution failure; the second lacked sufficient job/log detail.
Older test logs can also contain synthetic shutdown summaries from before the
LR-008 repair. Missing observations remain unknown; do not retrospectively mark
these runs successful or fabricate activity counts.

**Revisit when:** the same gap appears in a new run expected to emit the relevant
summary, on code containing the applicable repair, or an authorised historical
investigation obtains additional evidence. Coverage limits still belong in the
review even when no new issue is proposed.

## LR-006 — Other managed-tool messages

**Status:** Observed, with no first-party defect established; not blanket acceptance.
**Owner:** the agent performing the next requested log review.

Sampled GitHub-managed Dependabot jobs reported a registries-proxy parse message
and certificate-rehash warning while succeeding. Sonar installation emitted GPG
trust-model wording. CodeQL printed schemas describing deprecated options.
These messages alone do not establish registry/TLS failure, invalid signatures,
vulnerabilities or actual use of a deprecated option.

On 21 December [Dependabot submodules](https://github.com/chris-gillatt/thejokebot/actions/runs/50747932783)
again reported a certificate rehash warning. On 23 December the
[Python checks](https://github.com/chris-gillatt/thejokebot/actions/runs/51352092420)
included GPG trust wording. Both succeeded.

**Revisit when:** message context changes, registry/dependency retrieval fails,
signature verification fails, a certificate problem is demonstrated, or an
actually used option acquires a removal deadline. Verify the precise source and
impact before promoting a message to an actionable finding.

## LR-007 — Review evidence crowded out by routine telemetry

**Status:** Fixed in `7e01b45ec7603aca9f6318287f1be025e2fd939d` on
15 November 2026. **Owner:** the implementing agent for log-review maintenance.

Successful structured API telemetry previously filled the excerpt allowance.
The collector now excludes routine telemetry, prioritises errors/warnings and
unknown formats, and preserves omission counts. Replaying the affected archive
retained 14 signals with none omitted instead of truncating 366 later matches.

**Revisit when:** routine success records again crowd out meaningful evidence on
the repaired collector. Remaining keyword false positives still require review;
the collector is not a diagnostic classifier.

## LR-008 — Synthetic shutdown telemetry and capped usage inventory

**Status:** Fixed in `1fd1205df0d7e37c2ec1ccfa42202226ebd30795` on
15 November 2026. **Owner:** the implementing agent for usage-report maintenance.

Telemetry opt-out now applies at interpreter exit, preventing orphan synthetic
test summaries. Strict workflow identity validation remains intact. Oversized
usage-inventory searches now split within the existing query budget, deduplicate
boundaries and retain parent totals. The live reporter persisted a complete
1,059-run inventory; API-history coverage remains separately reported.

**Revisit when:** a repaired test run emits foreign telemetry, or inventory is
truncated despite fitting the query budget and timestamp bounds. Legitimate
budget exhaustion must still be reported as incomplete, not silenced.

## LR-009 — Posting receipt lost after Git transport failure

**Status:** Receipt restored and recovery tested locally on 19 December 2026.
Production reservation and receipt verified on 23 December 2026.
The [08:05 UTC run on 19 December](https://github.com/chris-gillatt/thejokebot/actions/runs/50463239091)
saved reservation `72047d27` and receipt `84e5252d`. The dashboard at
`90464a43` retained the restored 18 December slot. The only outstanding
miss was LR-013. Live recovery after another interruption remains untested.
**Owner:** `chris-gillatt`.

At 20:05 UTC on 18 December, the runner failed to connect to GitHub twice
during checkout, which then recovered. The posting command successfully
[published to Bluesky](https://bsky.app/profile/thejokebot.bsky.social/post/3n4xs6dicm22y).
The persistence step validated the checkpoint and created local commit
`54d8672`, but its first `git pull --rebase` hit the same transport error.
The step stopped before pushing. At the time, the three-attempt loop retried
failed pushes but exited on the first failed pull. This was one affected attempt
with three Git connection errors. The logs establish a runner-to-GitHub
connection failure, with the underlying cause unconfirmed.

Evidence: [posting run 50378031548, attempt 1, persistence step](https://github.com/chris-gillatt/thejokebot/actions/runs/50378031548/job/155422352944#step:10)
at `d95cf21832c5cf98f25ae7cf7dea1c79b15b1b71`. GitHub returned no
recovery artefact or reachable commit for the failed attempt. The
[next scheduled run](https://github.com/chris-gillatt/thejokebot/actions/runs/50416278324)
published a different joke and saved its own receipt. Posting state at `015a8a52`
lacked the earlier post's URI, CID and duplicate-check key. Both posts used
the same tags, consistent with the earlier tag rotation being lost. The
[dashboard snapshot](https://github.com/chris-gillatt/thejokebot/commit/b89aaac58d95f8cf3e1c131e5d7c11b7f795435f)
flagged uncertain persistence and recorded the slot as missed.

The verified receipt and tag advance restored all 42 slots in the original
seven-day delivery window. In a local simulation using separate Git checkouts,
the next runner recovered an accepted post after a lost create response.
Scheduled posts now require a pushed reservation. The shared Git helper
backs off after transient pull errors and failed pushes. The local transaction
work in [#136](https://github.com/chris-gillatt/thejokebot/issues/136),
[#137](https://github.com/chris-gillatt/thejokebot/issues/137) and
[#138](https://github.com/chris-gillatt/thejokebot/issues/138) still requires
live reconciliation if social or moderation receipts fail to reach main.

**Review trigger:** Reassess on any failed persistence step or unresolved
posting reservation.

## LR-010 — Follow-back verification stopped social processing

**Status:** Fixed in `9cbdc700`. Scheduled processing verified on 23 December.
**Owner:** `chris-gillatt`.

On 22 December at 20:26 UTC, [social run 51160870495/1](https://github.com/chris-gillatt/thejokebot/actions/runs/51160870495/job/158005494971#step:8)
at `b2d87fc0` reported “Follow-back did not converge” after three passes.
Two candidates remained, with no new candidates on passes two and three.
The exception escaped before interaction follows, joke replies and likes.
Commit `a55b5144` saved both receipts and cleared the pending intents.
On 23 December both public repository records matched the saved subject
hashes and timestamps. Both relationships were mutual. Delayed visibility
is plausible but unproven. The [next run](https://github.com/chris-gillatt/thejokebot/actions/runs/51185416355)
verified convergence at 22:24 UTC. No replay is needed.

On 23 December the regression test reproduced the two missing follows.
The new verifier checked both original records successfully in a read-only
live check. It requires the saved timestamp, subject, record URI and a
non-empty CID. A missing record still permits a legitimate re-follow.
Unverified accounts stay out of subsequent follow batches while replies and
likes can proceed before the workflow reports failure.

The [14:26 UTC summary](https://github.com/chris-gillatt/thejokebot/actions/runs/51355432612/job/158661612576#step:8)
at `2c4dc232` and [16:26 UTC summary](https://github.com/chris-gillatt/thejokebot/actions/runs/51380960820/job/158750294922#step:8)
at `a0959472` both recorded zero failures. The latter added one follow-back.
Its receipt at `76673ed5` matched the live record subject and time. Neither
summary establishes that the stale-list fallback was needed.

**Review trigger:** Reassess on renewed non-convergence or record verification failure.

## LR-011 — Quality gate failed on seasonal review input

**Status:** Fixed. **Owner:** seasonal review maintainer.

On 22 December at 15:08 UTC [Python tests 51090865661/1](https://github.com/chris-gillatt/thejokebot/actions/runs/51090865661/job/157760216363#step:13)
at `5bf9a83d` passed 1,384 tests. Sonar failed the new-code security rating
and reported `pythonsecurity:S8707` in `review_seasons._read`. Commit
`6b23f081` changed proposed rules to standard input. The [next analysis](https://github.com/chris-gillatt/thejokebot/actions/runs/51092319430/job/157765302460#step:13)
passed both checks. Sonar marks the finding fixed.

**Review trigger:** Reassess if configurable input paths return or the rule recurs.

## LR-012 — Four failed checks without jobs

**Status:** Cause unresolved, no merged change. **Owner:** `chris-gillatt`.

On 22 December at 12:37 UTC, one second after [PR #204](https://github.com/chris-gillatt/thejokebot/pull/204)
closed unmerged, four check suites at the empty planning commit `d5fe9f3c`
updated to failure. [Python tests](https://github.com/chris-gillatt/thejokebot/actions/runs/51041686544),
[Ruff](https://github.com/chris-gillatt/thejokebot/actions/runs/51041686629),
[configuration](https://github.com/chris-gillatt/thejokebot/actions/runs/51041686622)
and [CodeQL](https://github.com/chris-gillatt/thejokebot/actions/runs/51041686644)
each returned zero jobs on attempt 1. The timing suggests PR closure.
No runner diagnostic established the cause.

At 12:20 UTC on 23 December the [API usage report](https://github.com/chris-gillatt/thejokebot/actions/runs/51330612061/job/158576579043#step:5)
reported unavailable telemetry for these four runs. No additional failures
were identified.

**Review trigger:** Inspect approval and scheduling status if a live PR or
main shows the same pattern.

## LR-013 — Daily limit skipped a scheduled joke

**Status:** Timing allowance adjusted. **Owner:** posting maintainer.

At 04:06 UTC on 19 December [posting run 50441270817/1](https://github.com/chris-gillatt/thejokebot/actions/runs/50441270817/job/155637864119#step:7)
at `74c195f3` reported “daily limit” and skipped step 8 while succeeding.
Commit `a1eb6bd8` added 15 minutes of tolerance for schedule drift.
The 23 December 12:36 UTC dashboard showed 41 of 42 slots delivered over
seven days with only this historical miss.

The [23 December dashboard collector](https://github.com/chris-gillatt/thejokebot/actions/runs/51333742491/job/158587248715#step:5)
reported no activity summary for this same skipped slot at 12:36 UTC.

**Review trigger:** Check the rolling limit and spacing on another missed slot.

## LR-014 — Unavailable duration for a skipped repost job

**Status:** Reporting limitation. **Owner:** API usage maintainer.

At 12:20 UTC on 23 December the [usage report 51330612061/1](https://github.com/chris-gillatt/thejokebot/actions/runs/51330612061/job/158576579043#step:5)
at `46187c5a` reported “job usage unavailable” for one
[skipped job](https://github.com/chris-gillatt/thejokebot/actions/runs/51041408538/job/157590240799).
GitHub reported completion one second before the start. The reporter correctly
left the duration unknown. The cause of the inconsistent timestamps is unclear.

**Review trigger:** Reassess if repeated or observed on an executed job.

## LR-015 — Copilot cloud agent firewall warning

**Status:** Unresolved access observation. **Owner:** repository maintainer.

At 11:09 UTC on 22 December the [cloud agent processing step](https://github.com/chris-gillatt/thejokebot/actions/runs/51041687043/job/157591179791#step:17)
at `d5fe9f3c` reported “blocked by firewall rules” once in the sampled run.
The job succeeded. The excerpts do not establish which capability was affected.
LR-003 concerns a different Copilot review workflow.

**Review trigger:** Check the affected destination and task impact if a cloud
agent requires external access and cannot complete its task.

## Related records

Continue reading the [CodeQL observations](maintenance.md#codeql-observations)
and [dependency exceptions](maintenance.md#dependency-and-compatibility-exceptions) for
their existing scoped decisions. This register does not replace their owners,
review triggers or validation requirements.

An unavailable browser automation host is a tooling limitation of that session,
not a persistent dashboard defect. Record an unavailable check in the task's
validation notes; do not carry it forward as a product finding without evidence
of a product fault.
