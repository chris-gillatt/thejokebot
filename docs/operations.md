# Operations and Configuration

The [README](../README.md) covers the project at a glance. This guide covers local validation, runtime configuration and account maintenance.

## Local Setup and Validation

Use standard CPython 3.15.2 for the primary environment and follow the README's
Homebrew and `venv` locked-dependency installation steps. Recreate an existing
virtual environment when changing its interpreter. Python 3.14 is the minimum;
CI installs the hash-locked binary packages and runs the full suite on 3.15.2
with deprecation warnings visible.

Pyright and Ruff check against the Python 3.14 source baseline, which CodeQL
fully supports. The Python 3.15.2 CI job runs Sonar analysis with the Python 3.15
target and enforces the quality gate and zero unresolved issues. Dependabot
merges require the `tests` check.
`pyproject.toml` defines the application version and direct dependencies;
`requirements.lock` pins the complete environment. An editable install uses
`--no-deps` deliberately so it cannot resolve a different set of dependencies.

To regenerate the lock file after a separately reviewed dependency change:

```bash
pip-compile --upgrade --allow-unsafe --extra=dev --generate-hashes --output-file=requirements.lock --strip-extras pyproject.toml
```

Run `npm ci --ignore-scripts` once to install the locked Pyright quality tool when needed for code validation. Before a non-documentation push, run `./scripts/preflight-local.sh` as a separate command. It checks Ruff lint and format, Pyright, workflow lint, unit tests, application coverage (at least 90% overall and 95% of changed executable Python), and local CodeQL. For changes outside workflow definitions and documentation it also runs [both Sonar checks](#local-sonar-analysis). Install CodeQL on each machine (`brew install codeql` on macOS). A missing scanner, invalid report or any finding, including a note, stops preflight. See the [CodeQL observations](maintenance.md#codeql-observations). `./scripts/test-local.sh` runs only the tests.

**Docs-only SDLC exception**

For documentation-only changes, including prose-only agent instructions and
process guidance, do not run tests, preflight, builds, code lint/type checks,
coverage, CodeQL, Sonar or dependency audits. Do not install validation tools,
manually dispatch full CI or wait for full test/analysis gates solely for docs.
Review wording, links and formatting, confirm that only documentation changed,
run `git diff --check`, omit changelog entries, then rebase and push. Existing
automatic docs-only CI skips are sufficient.

Executable code, runtime configuration, workflows, dependency manifests/locks
and dashboard application assets are not documentation-only changes. Mixed
changes still require their normal relevant validation.

**Changelog completion gate**

Update [CHANGELOG.md](../CHANGELOG.md) in the same substantive commit as each
meaningful non-documentation feature, fix, configuration, workflow or dependency
change. Omit documentation-only updates, planning notes and prose-only
agent/process guidance. Mixed-change entries describe delivered effects, not
accompanying documentation edits. Before committing, check that applicable
entries describe the delivered effect and any breaking change; before completing
work, confirm the log is current alongside applicable validation and remote-check
results.
Group delivered changes by actual commit date, newest first; never create or
restore an `Unreleased` section. Preserve the retrospective pre-1.0.0 milestone
numbers, explicitly distinguished from original release tags and package
metadata; use verified package versions for actual releases. Follow the
[repository changelog policy](../AGENTS.md#changelog-policy)
for grouping and automation exclusions.

For a retrospective audit, start with your authored commits:

```bash
git --no-pager log --author="$(git config user.name)" --date=short --format='%h %ad %s'
```

Also check meaningful agent and Dependabot commits. Omit routine automated
state/dashboard-data refreshes and issue-link-only commits. Backfill using actual
commit dates and stable commit links, not a bullet for every automation run.

Ruff's rule selection and file inclusion are explicit so a tool upgrade does not silently broaden the established lint policy. Keep runtime packages hash-locked, GitHub Actions SHA-pinned, and the dashboard's Chart.js version and integrity hash in sync.

To sync your checkout, use `git pull --rebase && git submodule update --init --recursive`. The `references/` submodules are read-only upstream resources, not runtime, build or dashboard dependencies. Dependabot checks their upstream default branches weekly on Monday at 06:30 Europe/London and groups available pin updates into a PR. The existing merge workflow accepts only the three registered reference paths and merges the checked head after its checks pass. Reference-only PRs skip Python tests, coverage and Sonar; lint, runtime-configuration and CodeQL checks still apply. Mixed reference/dependency/workflow changes retain the full checks, including Sonar. Nested submodules follow their parent's committed pins rather than receiving independent updates. Do not edit upstream content locally. Apply the relevant code-validation or docs-only review before syncing and pushing; scheduled workflows may update `main` while work is in progress.

Preview the staged GitHub Pages dashboard locally with `./scripts/preview-dashboard.sh` at <http://localhost:8765/>. Set `DASHBOARD_PREVIEW_PORT` to change the port. The dashboard publishes public aggregate metrics every six hours, keeps UTC monthly history, and never exports audience identifiers or raw workflow logs. Its Audience and Operations views distinguish sampled counts from reconstructed activity.

The Operations pulse names failed or overdue workflows and reports consecutive completed-run failures. A workflow failure is not necessarily a Python test failure: inspect its GitHub Actions logs to identify the failed step. If a failed attempt reports completed changes, its alert includes the run ID and attempt; verify saved state against completed actions before retrying. This warns of uncertain persistence, not proven lost state. A later successful retry does not erase the earlier observation within the alert's 24-hour window. An overdue joke-request checkpoint points to the Follows and likes workflow. Unrecognised alert types are shown explicitly rather than hidden behind a generic warning.

Activity collection reads recognised telemetry from completed successful and failed production attempts using attempt-specific log downloads. Cached and archived records retain workflow, run ID and attempt separately, with the observed conclusion when available. Queued and running attempts do not supply completed outcomes. Missing, expired or malformed logs remain unavailable evidence; planned follows without a completion summary do not establish failed-attempt activity. Legacy archives retain their known aggregates without invented conclusions or counters.

Measured posting outcomes contribute to provider supply even when the workflow later fails; they never turn that attempt into a successful workflow or an extra scheduled slot. Other measured action counters include failed attempts as completed attempts, not successful runs or distinct-account counts. Daily follows sum observed completed actions; daily unfollows use the greater of summed attempt counters and saved receipts, rather than adding receipts again. Daily joke-post totals remain backed by posting receipts, so a failed checkpoint can leave a confirmed provider publication without a matching daily posting receipt.

Audience source counts are completed outgoing follows, not incoming follower acquisitions. Follow completion divides completed follows by that source's measured candidates, eligible accounts or selected accounts; these denominators are not interchangeable. The historical JSON fields `acquired` and `success_rate` retain those outgoing-follow meanings for compatibility. Day-30 and day-90 relationship outcomes show how many observed cohort accounts follow the bot, with sample sizes and overdue observations. Follow-back cohorts began as existing followers, so their outcome describes retention rather than new reciprocity. Cohort outcomes are not causal attribution and do not share the rolling activity window. The network-protection duration is rendered from the collected configuration, never a hard-coded day count.

Audience and Operations have independent historical date controls: seven, 30 or 90 days, year to date, all available history, or inclusive custom UTC dates. Today is excluded because it is incomplete. Selected-period summaries compare against the immediately preceding equal-length period. Current counters, current rolling operational cards, source activity, fixed-age cohorts and top-post controls retain their separately labelled scopes.

Audience history uses the compact daily archive plus recent six-hour samples; Operations loads only monthly partitions needed for its selected period, comparison period and baseline day. Missing days remain gaps, not zeroes. Publication/follow period totals require complete daily coverage; partial observations are explicitly labelled subtotals with their covered-day counts and no comparison. Sampled account and visible-engagement changes require observations near both boundaries. A missing comparison or zero baseline never produces an infinite percentage. Availability notes describe loaded observations, not invented earlier measurements.

Historical workflow reliability counts observed successful and failed completed attempts, including retries, and excludes running/cancelled attempts from that denominator. Posting pressure uses runs with explicit provider telemetry. The delivery trend is a sampled rolling seven-day slot-delivery rate, not a daily total; rolling windows are never summed. Recorded unfollow events provide maintenance context; release and schedule changes are not inferred. Archive failures leave previous charts intact with an explicit error and retry instructions.

Operations leads with observed delivery slots, joke-request checkpoint time and the last observed moderation remainder. Production and CI alerts are separate: a CI failure does not prove an operational failure, and passing CI does not prove a post was delivered. Component rows show source observation times and the last successful workflow separately from dashboard regeneration. Cached social/moderation/maintenance summaries use their recorded run times; provider availability uses each recorded health-check time. Existing workflow cadence plus two hours defines overdue source observations; the existing eight-hour page-level collection warning is unchanged.

The selected Operations period includes failed workflow episodes grouped until the next observed successful workflow. Incident ordering and period membership use completion/update timestamps, falling back to recorded creation times for older receipts; a retry does not recover an incident at its original run creation time. Recovery describes workflow success, not proven recovery of posting, social actions or saved state. Running, queued and cancelled attempts do not establish recovery. Exact run/attempt links and available failed-step names support investigation. The collector fetches paginated jobs for failed run attempts, reuses successful metadata receipts from monthly history, and retries unavailable metadata on later collections. API/validation failures are reported as warnings and missing step detail, not fabricated step names or healthy outcomes. Only explicitly named first-party workflow steps are allowlisted; default command text, arbitrary API strings, raw logs and private identifiers are never exported.

Closed-slot exceptions list actual scheduled UTC times and single-use publication matches over the retained recent 30 days, independently of the historical selector. The keyboard inspection button focuses the labelled scroll region without adding a non-interactive element to the static tab order. A delayed slot is more than 30 minutes late within the existing two-hour match window; missed means no matching publication within that window. Open slots are excluded. The maintenance remainder is the sum of unreviewed candidates across historical runs, not a currently observed queue, and can count repeated accounts.

Provider supply follows the selected Operations period, not the cumulative retained-joke table. Publication shares count only confirmed published run outcomes; selecting a provider before a failed publication does not add to its share. Retries and manual runs count as separate workflow attempts, not scheduled delivery slots. The concentration index is the sum of squared publication shares: 1 means a single observed source; lower values indicate a more distributed mix. Daily gaps are absent observations, never zero concentration.

New `Provider candidates` log summaries contain only allowlisted provider names and integer counters. They distinguish provider visits, candidate fetch calls, returned candidates, successful selections, confirmed publications, duplicate/length rejections, exhausted visits and network/provider errors. Rejections before an eventual successful selection are retained. Internal transport retries are not separate candidate calls. Content rejection divides duplicate/length rejects by returned candidates; fetch error rate divides failed fetch calls by all candidate calls. Reaching the candidate limit is exhaustion, not endpoint failure. Availability checks measure endpoint or local-source access, not fresh-candidate supply.

Historical aggregate-only runs still contribute known publication outcomes but never invented candidate counters. Tables disclose both outcome and detailed-telemetry sample counts, and previous-period rejection changes and daily provider trends use only measured candidate samples. Static fallback appears in publication contribution without fabricated candidate-fetch data. These changes are descriptive, not new advisory thresholds or automatic provider-rotation changes. Equal-age engagement comparisons remain in Audience.

Comparable-age joke performance uses the existing six-hour collection schedule and complete public author-feed fetch. The first available observation in `[24, 30)` or `[168, 174)` hours is immutable, including when later engagement counts change. The dashboard labels these as age bands, not exact 24-hour or seven-day readings. Missing, hidden or deleted posts cannot supply an observation; a closed window remains missed and is never backfilled. Failed/incomplete fetches abort collection rather than recording partial samples.

Checkpoint receipts are persisted in `state/dashboard_engagement.json` and excluded from Pages. This repository is public: receipts contain only public bot-post URIs, publication/provider metadata, observation times and interaction counts, never audience identifiers or private text. Public metrics contain aggregates and currently visible public top-joke summaries. Previously observed hidden/deleted posts retain their aggregate contribution but are removed from top-joke links. Receipts and derived publishing-month history are retained for 400 days, with the original collection start disclosed.

Each age band compares the most recent 30 complete UTC publishing days whose entire observation windows have closed with the preceding 30 such days. It shows mean, median, observed/eligible sample counts, missed checkpoints, zero-interaction share and observed interaction-type totals. Pre-tracking checkpoints are excluded from the eligible denominator. There is no invented pre-collection checkpoint history. Provider and UTC publishing-hour comparisons use the same mature cohort and require 30 observed posts per group before displaying averages; they are descriptive, not causal evidence or impressions-based engagement rates. Publishing hour is the actual UTC publication hour, not a reconstructed scheduled slot. Existing cumulative visible totals and current-total top-post rankings remain separately labelled.

Follower totals are collection-time snapshots; missing historical follower totals remain blank rather than being estimated. Up to 30 days of following and profile-post totals can be reconstructed from aggregate successful-action logs and retained post timestamps, while joke-post, follow and unfollow activity is shown by day. The all-time view loads daily points from monthly history on demand. Audience growth combines follow-backs, interaction-led and discovery follows with source-specific success rates; 30/90-day reciprocity cohorts are reported only when observed. Pending checkpoints keep account hashes in repository state; Pages publishes aggregate results only. Source-specific impressions, sentiment, demographics and individual audience outcomes require their own privacy-safe evidence.

### API usage and quotas

The [API usage workflow](../.github/workflows/api_usage_report.yml) collects
observations at 00:10, 06:10, 12:10 and 18:10 UTC before dashboard refreshes.
It warns at the configured 80% threshold for applicable known quotas and keeps
account actions running. Authoritative server quota headers take precedence.
Documentation changes are flagged for review before quota values are revised.

The reporter counts HTTP attempts from shared Python clients, including
login, retries and failures. GitHub CLI calls and third-party Actions are
outside that request count. The [sanitised repository cache](../state/api_usage.json)
contains no credentials, request bodies, query strings or audience identifiers.
Pages receives the [aggregate report](../dashboard/data/api_usage.json). Missing,
expired or incomplete observations remain unknown. Public AppView traffic has
no assumed quota.

Actions job minutes measure observed execution time, including parallel jobs
and distinct attempts. Queue time and billing are outside that measure.
GitHub search caps and collector limits can leave incomplete inventory; the
dashboard reports coverage separately. The
[reporter](../src/thejokebot/commands/api_usage_report.py) and
[reviewed limits](../resources/api_limits.json) define the sampling bounds.

## Configuration

Copy `.env.example` to the ignored `.env` file for local use. Keep secrets out of `resources/jokebot_runtime_config.json`. Production workflows use `BLUESKY_USERNAME` and `BLUESKY_APP_PASSWORD` with `BLUESKY_PASSWORD_SOURCE=app_password`. Local use of the full account password requires an explicit `BLUESKY_PASSWORD_SOURCE=account_password` and `BLUESKY_PASSWORD`; credentials are never selected automatically. `BLUESKY_SESSION_CACHE_KEY` encrypts cached production sessions. `API_NINJAS_API_KEY` is optional for the backup provider.

When session restore is enabled, the authenticated session DID is checked against
the configured DID or the DID currently resolved from the configured handle
before the client is returned to a command. The profile is loaded only for that
verified DID. A mismatch removes the cached session and falls back to the
configured credentials. Transient identity-read failures use the bounded login
retry setting; if identity remains unverified, login fails rather than allowing
account actions. Workflow session caches are not account-namespaced, so this
runtime check is required when the configured account changes.

The non-secret runtime config contains posting, follow-fellows, follows-and-likes, unfollow, reports and workflow schedule settings. Commands require the tracked config to be readable and valid. Supported environment variables override individual settings. Validate the config and active workflow schedules with `thejokebot-validate-runtime-config` (or its installed `.venv/bin/` entry point).

| Control | Use |
|---|---|
| `BLUESKY_DRY_RUN=true` | Log supported social actions without applying them; also preview starter-pack changes. |
| `BLUESKY_ACTION_DELAY_SECONDS` | Delay follow, unfollow and like actions. |
| `BLUESKY_NETWORK_RETRY_ATTEMPTS`, `BLUESKY_NETWORK_RETRY_DELAY_SECONDS`, `BLUESKY_NETWORK_RETRY_BACKOFF_FACTOR` | Bound transient network retries. |
| `BLUESKY_UNFOLLOW_MAX_ACTIONS`, `BLUESKY_UNFOLLOW_BATCH_SIZE`, `BLUESKY_UNFOLLOW_BATCH_PAUSE_SECONDS` | Limit and pace unfollows; `0` removes the action cap. |
| `BLUESKY_UNFOLLOW_IGNORE` | Protect comma-separated fully qualified handles. |
| `BLUESKY_BLOCK_DIDS` | Private repository variable for blocks to restore before social actions. |
| `BLUESKY_JOKE_PROVIDER` | Force a named joke provider instead of normal rotation. |
| `BLUESKY_REPORT_MAX_PAGES`, `BLUESKY_REPORT_PAGE_LIMIT`, `BLUESKY_REPORT_MAX_UNRESOLVED_ATTEMPTS` | Bound report notification processing. |

The full list of settings and defaults is in `.env.example` and `resources/jokebot_runtime_config.json`. The validator rejects unsafe schedule and action-limit combinations. Unfollow normally protects newly followed accounts for 90 days and batches actions with pauses.

## Commands

Installed entry points are available under `.venv/bin/`:

| Command | Purpose |
|---|---|
| `thejokebot-post-joke` | Post a joke using provider rotation, duplicate checks and hashtag rotation. |
| `thejokebot-follows-and-likes` | Follow back, respond to interactions and explicit tagged joke requests, like replies and follow liked/reposted content creators. |
| `thejokebot-follow-fellows` | Discover accounts through rotating search tags. |
| `thejokebot-unfollow` | Remove non-reciprocal follows subject to grace and protection rules. |
| `thejokebot-process-reports`, `thejokebot-create-report-prs` | Process `#report` replies and propose denylist changes. |
| `thejokebot-collect-dashboard-metrics` | Collect public aggregate dashboard data. |
| `thejokebot-manage-starter-pack` | Preview or synchronise the configured list and starter pack. |
| `thejokebot-acknowledge-starter-packs` | Baseline known memberships or preview a popular-joke thank-you; publishing requires explicit approval. |
| `thejokebot-validate-runtime-config`, `thejokebot-validate-unfollow-ignore` | Validate configuration and protected unfollow handles. |
| `thejokebot-verify-latest-joke-post` | Check read-only for a recent post. |

## Account Maintenance

### Read-only transport review

Production uses the SDK's native httpx transport with a 30-second timeout.
The former requests/urllib3 adapter was removed after two independent
GitHub-hosted comparisons and a local comparison passed on 2 November 2026.

Dispatch `bluesky_check_transport` on `main` for a native SDK check from a
GitHub-hosted runner. It makes one fresh credential-login attempt, verifies the
authenticated session and performs three profile reads with identity checks.
Requests use a 30-second timeout; the job is capped at ten minutes. The probe
does not retry, post, follow, delete, save state or read/write cached sessions.
It creates authentication sessions but does not publish their tokens.

Logs contain package versions, completed phases, read counts, exception class
names and HTTP status codes only, not response bodies, identities or credentials.
Failure exits non-zero, with no automatic fallback or production changes.
Success establishes current read-only connectivity, not permanent availability
or verified posting. A new block needs investigation and a separately validated
transport change, not automatic installation of a browser-compatible client.
A 403 alone does not establish which firewall rule or TLS property caused it.

### Social and report actions

An explicit mention such as `@thejokebot.bsky.social tell me a joke` requests a threaded reply. The bot also accepts “tell us a joke”, “give me a joke”, “joke please” and “joke, please”. The two-hourly social workflow sends at most two replies per requester and six replies overall per run. Requests are handled oldest first; those above either limit are discarded when the run advances its checkpoint. Reply jokes come from the bundled jokebook, carry the normal rotating tags, and do not consume the main posting workflow's 730-day uniqueness pool. The workflow excludes reports and checks for an existing bot reply before posting. To report an unsuitable posted joke, reply to the joke with standalone `#report`. The report workflow opens a denylist PR for maintainer review; after merge, a later run removes the approved post.

Starter-pack settings live in `resources/jokebot_starter_pack.json`. Dispatch
`bluesky_manage_starter_pack` with `apply_changes=false` to preview; use
`apply_changes=true` only for deliberate live changes. Setup and sync publish
pack metadata, and pull refreshes the tracked metadata. The manager reads the
source list for validation. Members of the enabled source list retain unfollow
protection.

The unfollow command resolves every configured protected handle and completely
reads the enabled source list before preparing candidates. Missing or malformed
member data, lookup failures and incomplete pagination stop the run with a
non-zero status before state reconciliation or unfollow actions. Missing config
also stops the job. Use `enabled: false` to disable list-based protection.
A valid empty list is allowed.

For read-only inclusion checks, run `thejokebot-inspect-starter-packs` or dispatch the manual-only `bluesky_inspect_starter_packs` workflow. It checks retained packs discovered through attributed follows; add an explicit canonical AT URI with `--pack-uri` (repeatable locally) or the workflow's `pack_uri` input to test a known pack that has not produced a follow. The JSON report is written to `.agent-tmp/starter_pack_membership.json` locally and printed in workflow logs. It never posts, follows, changes runtime state, or publishes dashboard membership data.

The prototype checks at most 20 candidate packs, 10 list pages per pack and 100 members per page, with a 60-second request budget. In-flight requests may finish later, but another request or retry cannot start after that budget expires. A matching member is positive evidence; `not_member` means no match was found in a complete list traversal. Failed, mismatched or incomplete reads are `unknown`; candidate caps and runtime exhaustion report unchecked packs explicitly. Individual list-member identifiers are not included in the report. This is partial candidate verification, not a complete list of packs containing TJB, and it cannot establish when inclusion occurred. A successful workflow means a diagnostic report was produced, not that every pack was discovered or classified.

Current canonical schemas are maintained in [bluesky-social/bsky](https://github.com/bluesky-social/bsky/tree/main/lexicons/app/bsky/graph). [`getStarterPacksWithMembership`](https://github.com/bluesky-social/bsky/blob/main/lexicons/app/bsky/graph/getStarterPacksWithMembership.json) enumerates packs created by the session user, so it cannot provide a global reverse lookup. Known-candidate verification uses [`getStarterPack`](https://github.com/bluesky-social/bsky/blob/main/lexicons/app/bsky/graph/getStarterPack.json) and its underlying list.

### Reviewed repost pilot (#146)

The `bluesky_review_reposts` workflow runs at **09:15 UTC daily**. Until the
repository variable `BLUESKY_REPOSTS_ENABLED` is exactly `true`, scheduled runs
only refresh retained-repost inventory for the stats page; they do not discover
candidates, create review issues or change the Bluesky account.

The production queue was enabled with maintainer approval on 14 November 2026.
The [first discovery run](https://github.com/chris-gillatt/thejokebot/actions/runs/43592478351)
created and persisted five public reviews without approving any repost.
Publication and removal require separate approvals. On 6 December 2026,
the [publication review](https://github.com/chris-gillatt/thejokebot/issues/182#issuecomment-7455981735)
and [removal review](https://github.com/chris-gillatt/thejokebot/issues/185#issuecomment-7456047002)
verified both actions on Bluesky. TJB's repost record was gone after removal,
and the original post remained available with the same CID.

Start with `thejokebot-review-reposts --mode preview`, or manually dispatch the
workflow with its default `preview=true`. Inspect
`.agent-tmp/repost_preview.html` and `.json`; the workflow uploads both as a
seven-day artifact. Preview does not create issues, repost, remove content or
save social state. Images and any saved reply context are included alongside original
links. Inspect the preview and obtain explicit maintainer approval before
enabling the queue. Queue activation does not authorise publication or removal;
each account action requires its own approved review.

After activation, daily discovery rotates through at most 50 historical repost
authors, ordered by retained repost count, reading at most 20 feed entries each.
It also searches up to 20 top posts per humour tag within the same 180-second
read budget. Both follow-fellows and repost discovery use
`follow_fellows.hashtags` in the runtime configuration, including `meme` and
`memes`; the generic `followback` tag is not a humour signal.

New candidates must be standalone text/image originals matching a shared humour
tag and no older than `repost_reviews.max_post_age_days` (default seven days)
at discovery. Tags in text, rich-text facets and record tags are recognised
case-insensitively. Replies, future-dated posts, quotes, video and external embeds
are excluded, as are explicit no-repost requests in text, image alt text or tags.
Confirmed missing/blocked historical profiles are logged and skipped; other API
failures still abort discovery.

Eligible posts are ranked by the author's retained repost count, then likes plus
reposts, then original creation time. This is a relevance heuristic, not a humour
or image-content classifier. At most five automatic suggestion issues may be
created in any rolling seven days, including closed or rejected reviews.

For an explicitly authorised fresh review window, manually dispatch
`bluesky_review_reposts` with `preview=false` and `reset_rejected_budget=true`.
This verifies rejected, bot-owned review issues against GitHub and credits only
those rejections before discovering new suggestions. Their issue bindings,
creation dates, rejection decisions and receipts remain intact; each credited
record stores `quota_reset_at`. Pending, uncertain and published actions are
not exempted. Ordinary schedules never reset the allowance. Fresh issues still
expire seven days after creation and require individual approval; enablement
does not automatically end after seven days.

Actual issue creation times control the allowance; pending proposals reserve
capacity and uncertain delivery attempts retain it until reconciled. The limit
is rechecked immediately before issue creation, so retries and delayed delivery
cannot bypass it. Daily inventory and expiry checks continue. Select at most one
post per author per run; fewer than five suggestions are fine.
Read-only previews can show replacements even after the weekly budget is spent,
but do not reset it or create issues. Removal reports do not consume the
automatic suggestion allowance. Existing reposts and previously reviewed
subjects remain excluded. Authenticated viewer status is checked again
immediately before publication. Previously saved reply reviews retain their
exact context checks.

Reviews are **public GitHub issues**, assigned to the maintainer. A user with
verified write/maintain/admin permission closes one as **completed** to approve
immediate publication, or **not planned** to reject. The saved URI/CID and thread
context, not editable issue text, control approval. Expired, changed,
unavailable, blocked, muted or labelled content cannot publish. Wait for the
bot's confirmation comment: closing an issue is approval, not proof of success.
GitHub email delivery depends on notification settings.

All eight workflows sharing the social/posting state lock use `queue: max`,
retaining up to 100 waiting runs without cancelling a running writer. GitHub's
default single pending slot otherwise replaces older waiting issue events;
runs beyond the 100-slot limit can still be cancelled.

Live issue processing and daily discovery also reconcile closed, saved review
bindings before discovery or inventory reads. They use the current GitHub issue
and its actual closer, then independently recheck identity, timestamps and
current write/maintain/admin permission. Bot closures are not human approvals;
binding, permission or concurrent-edit mismatches fail explicitly. No ordinary
issues are enumerated or modified. Preview and inventory-only modes never
reconcile approval decisions.

An expired approval whose account action has not started expires without
publishing or removing anything. Known receipts retain read-only reconciliation;
uncertain actions are never blindly repeated. Confirmed terminal outcomes and
late duplicate events cannot create another repost or confirmation comment.
Unconfirmed outcome comments can be recovered through the authorised decision.

New suggestion issues have the `repost-review` label. After seven days, automatic
housekeeping closes only labelled, bot-owned issues whose immutable ID, number
and exact review title match saved repost proposals. It adds an explanatory
comment and uses **not planned**, never completed. Ordinary bugs, feature
requests and all unrelated issues are strictly outside this housekeeping, even
if someone adds the label to them.

Add `keep-open` to exempt a suggestion from automatic closure. Its seven-day
approval deadline still expires: an issue remaining open is not permission to
publish stale content. Removing the exemption allows the next successful daily
run to close the expired review. Exempt issues can therefore increase the open
issue count beyond five.

Use the [repost report form](https://github.com/chris-gillatt/thejokebot/issues/new?template=repost_report.yml)
with the original post link or canonical AT URI. The activated pilot identifies
TJB's current repost and adds a removal review to that issue; authorised
completed closure removes only TJB's repost record, never the original author's
post. Image-only posts are supported. A deleted or changed original does not
prevent review of the exact retained repost record. Replies to another author's
original do not reliably notify TJB; reports are public, so omit private data.

Review outcomes live in social state. A failed write is not blindly retried:
known receipts can be verified without another create; an unknown outcome
requires investigation. Preserve `publishing`/`removing`/`uncertain` entries and ambiguous
GitHub delivery markers. Rerunning the same failed issue workflow can recover
a missing confirmation comment without repeating a confirmed account action.
State persistence is attempted even after live failures.

For an inventory-only local refresh, use
`thejokebot-review-reposts --mode inventory`; it saves social state but performs
no account actions and does not require pilot activation. Global dry-run mode
forbids this checkpoint. Commit/persist refreshed state before a later workflow
uses it.

The stats page shows retained reposts, distinct authors, ranked public handles,
counts/shares, daily activity and text/image/reply breakdowns. Seven-day and
30-day rolling periods end at the last complete inventory scan; “all retained”
is not “all reposts ever made”. Missing originals remain unknown, not invented
text posts or known non-replies. Removed history and manual/automated provenance
cannot be reconstructed. Confirmed pilot publications/removals, pending reviews
and uncertain outcomes are separate; an original's engagement is not attributed
to TJB's repost.

### Starter-pack acknowledgement pilot (#115)

The pilot uses retained attributed-follow packs and explicit pack URIs only.
First run `thejokebot-acknowledge-starter-packs --mode baseline`: every candidate
must be classified, existing memberships are permanently baselined without a
thank-you, and already-initialised baselines cannot be reset by rerunning it.
Candidates observed absent can become eligible later; newly discovered members
are newly *observed*, not proof of a recent inclusion date.

The default `--mode preview` is read-only. It proposes at most one thank-you per
run: a current creator mention, one random eligible original from the dashboard's
top six by combined engagement, and a starter-pack link. Metrics must be no more
than 48 hours old. Original author, current URI/CID, local posting history and
moderation exclusions are rechecked. Missing, deleted, quoted, reply or moderated
posts are not selected. The message says “popular”, not “most liked”.

Review `.agent-tmp/starter_pack_acknowledgements.json` and the accompanying
`.html` draft. The HTML embeds the live original joke, but is not a published
Bluesky thank-you. Likes on a thank-you and the original remain distinct.
The manual `bluesky_acknowledge_starter_packs` workflow supports only baseline
and preview; it has no schedule or publish mode and prints the proposed JSON.

After explicit approval, local
`thejokebot-acknowledge-starter-packs --mode publish --pack-uri <approved-at-uri>`
uses that exact saved preview. **This performs a live public action.** Keep it
disabled until review; use a test account to verify actual quote rendering.
`BLUESKY_DRY_RUN=true` forbids both publishing and baseline writes.

The permanent `starter_pack_acknowledgements` ledger lives in social state and
is never age-pruned. Baseline/published packs remain ineligible after removal and
re-addition. Publish saves an immutable pending intent before the network write,
uses a deterministic record key and a repository commit compare-and-swap, and
confirms the exact record before marking it published. Uncertain writes are
never blindly retried: the next attempt reads that key first. Read errors,
changed creator handles/CIDs, mismatched records and unverified membership
withhold publication with an explicit error. Preserve pending entries for
investigation; never delete them merely to retry. Commit and push social state
even after a local publish failure before running any further account actions.

Automated activation, live thank-you rendering approval, broader discovery and
dashboard membership publication remain separate follow-up work under #115.

Fellow discovery reads TJB's saved custom feeds from its Bluesky preferences before searching the configured hashtags. No separate feed list is needed: saving or removing a custom feed in Bluesky changes the discovery sources. Built-in timelines and saved lists are excluded. Current saved-feed preferences take precedence over the legacy format, including when the current list is empty.

Each run samples one page of up to `follow_fellows.search_limit` posts (at most 100) from up to 10 saved custom feeds. When there are more than 10, a persisted offset rotates through the saved feeds after each successful live scan, even if it finds no accounts to follow. Failed reads and dry runs do not advance that offset. Candidates are the original post authors, including when a feed entry is a repost. Authenticated profile checks skip candidates who are already followed, blocked, muted or missing relationship data. Feeds and hashtags share one target drawn uniformly between `min_follow_target` and `global_follow_limit` (96–161 inclusive). The workflow can follow fewer accounts when eligible candidates are scarce or follow attempts fail. Saved feeds are allocated first. The per-source initial allocation (`per_tag_limit`, currently 12), duplicate filtering, unfollow-history exclusions, follow grace and action pacing still apply.

Discovery requires successful saved-preference, saved-feed and batched profile reads before following anyone. A failed prerequisite read aborts the run without follow actions. No saved custom feeds is a valid result and leaves hashtag discovery active. Dispatch `bluesky_follow_fellows` with `dry_run=true` to preview candidates without following accounts or changing social state. Local runs can use `BLUESKY_DRY_RUN=true`.

On Wednesdays and Fridays, the 09:10 Singapore time trigger selects one of
seven equally likely slots from 09:10 to 09:40. GitHub queueing can delay the
actual start. The nonzero slots use repository environments named
`follow-discovery-delay-5`, `-10`, `-15`, `-20`, `-25` and `-30`, each with
the matching wait timer in minutes and no environment secrets. Configure
these timers before enabling the workflow in a new repository. GitHub holds
the timer before assigning a runner to the release job. Discovery takes the
shared state lock after the timer clears. Manual runs skip slot selection and
the timer.

Both social and unfollow runs completely read the authenticated account's
`app.bsky.feed.like` and `app.bsky.feed.repost` repository collections. This
covers manual actions in Bluesky as well as automated actions, including
existing records on the first scan. Creator DIDs are retained permanently in
`follow_tracking.content_creator_dids` in social state, independently of the
90-day follow grace period. Unliking/removing a repost later does not remove a
recorded protection. Historical interactions deleted before the first scan
cannot be reconstructed. Quote posts are not repost records and are not
included in this feature. Valid custom-feed likes are logged and skipped:
liking a feed does not follow or protect its creator. Malformed subject URIs
still stop the scan.

After reply liking, each two-hour social run follows at most
`follows_and_likes.content_follow_max_actions` creators (currently **10**).
The cap applies to this additional phase only; follow-back and incoming
interaction processing retain their existing behaviour. Already-followed,
grace-protected, directly/list-blocked, muted and unavailable accounts are
skipped. Follow grace also prevents another create while following-list and
profile reads lag behind a confirmed follow. Explicit unfollow-history
exclusions (including `manual_block`) remain authoritative; an earlier automatic
`not_following_back` unfollow does not prevent a creator follow. New follows use
the existing deterministic record intents, action pacing, grace and checkpoints.
Creator follows contribute to the existing interaction-led aggregate counters
and cohorts; no creator identifiers are added to public dashboard metrics.
Each confirmed follow updates the run's count immediately, so a later rejected
action cannot erase earlier completed actions from a failed run's summary.
Checkpoint persistence failures still propagate and stop the run.

Each collection is bounded to 100 pages of 100 records, with a shared
120-second scan budget checked before each request/retry and after each
response. Invalid records, repeated cursors, API errors or incomplete reads
fail the scan rather than treating missing creators as unprotected. Neither
collection is checkpointed unless both reads complete. Unfollow runs refresh
these protections before selecting any candidate and fail without unfollowing
if that refresh fails. Dry runs preview the same protections and follow cap
without state writes or account actions. These are full scans, not timestamp
watermarks: automated likes have deterministic keys that need not sort by
creation time.

Unfollow runs commit grace reconciliation and candidate selection against fresh social state in a locked transaction before making changes to Bluesky. Each confirmed unfollow is checkpointed immediately in a fresh transaction; a later failure or throttle cannot discard earlier confirmed history or overwrite newer unrelated social fields. A checkpoint persistence failure stops the run. The workflow attempts to publish valid checkpoint JSON even when the command fails; invalid JSON is never committed by that step. Dry runs preview reconciliation without saving social state. Existing workflow concurrency still serialises social jobs; local file locks do not replace that control.

Social processing checkpoints explicit operations against fresh state rather than saving its whole working snapshot. Follow acquisitions, completed starter-pack scans, each page of confirmed likes, and joke-request receipts are saved independently. Joke-request scan checkpoints never move backwards, and equal-time boundaries are merged. If starter-pack attribution changes during a scan, that scan is rejected for a fresh retry instead of risking duplicate counts. Joke replies retain their single send attempt and live-thread duplicate verification; confirmed reply receipts update posting and social state together under their locks. The workflow attempts to publish valid checkpoint JSON after command failures. Dispatch `bluesky_follows_and_likes` with `dry_run=true` for a preview without account actions or state writes.

Report processing checkpoints confirmed deletions immediately and replays notification-resolution operations against fresh moderation state. Only completed scans advance the last-successful-poll timestamp. Pending acknowledgements retain the minimal reply/root references needed for retry even after a notification is marked processed; confirmed or permanently rejected acknowledgements clear the queue. Before a single acknowledgement send attempt, the bot verifies the report thread and looks for its exact existing acknowledgement, allowing recovery after an ambiguous write without a second post. Proposal output is written atomically before recording its scan checkpoint. Valid moderation checkpoints are published after command failures. Dispatch `bluesky_process_reports` with `dry_run=true` to preview collection without deletions, acknowledgements, checkpoint writes or PR creation.

Report proposals enter a durable moderation outbox in the same transaction that marks their notifications processed. Delivery retries that outbox even if the temporary proposals file is absent or empty. Pending entries retain the encoded joke, provider, source links and reason; reporter identifiers and reply text are not copied into the outbox. A matching same-repository review PR targeting `main`, whether open, closed or merged, is required before clearing the entry. Closed reviews are respected without reopening or recreating them. If a report branch exists without a PR, its changed files and content are checked against the original branch base before creating the missing review PR; unrelated or mismatched changes require investigation. API and delivery failures retain the proposal and fail the workflow visibly. Verified delivery receipts are saved even after another proposal fails, with a `main` branch check preventing an unapproved report branch from being pushed as state. Delivery receipts retain the latest 5,000 proposal keys; older reports still check PR history before creating anything.

Jokebook-origin report reviews propose both removal from the bundled jokebook
and a denylist instruction for the reported source post. Neither resource change
is approved merely by opening or closing the PR: deletion uses only the approved
resources on `main`. Once merged, the next report run deletes the source post
through the normal checkpointed deletion path, and the denylist suppresses the
same joke from every provider. Existing exclusions for other source posts are
preserved. If one resource change is already present, the review proposes only
the remaining work; if both are present but no matching review can be verified,
delivery stops for investigation rather than inventing approval. Orphan recovery
requires the exact remaining resource changes and rejects altered or extra files.

Approved-post removal timing is prospective. A newly persisted valid report proposal
starts one timer per source post; a successful approved deletion finishes it in
the same locked transaction as its deletion receipt. Retries preserve the start
time. Permanent deletion failures retain their existing deduplication behaviour
but do not produce timing samples. Existing notifications, outbox entries and
identifier-only receipts are not backfilled. Moderation state retains pending
timers keyed by a post-URI hash and the latest 5,000 anonymous completed samples.
The dashboard publishes only a 30-day completion count, coverage start and median
duration; the median remains `Collecting` below three samples. Timing includes
review and polling delays, excludes closed reviews without removal, and does not
measure all report outcomes or a live queue. Dry runs do not start timers. A
backwards clock omits the affected sample with a warning without losing the
deletion checkpoint.

To enforce account blocks, set private repository variable `BLUESKY_BLOCK_DIDS` to one stable DID per line, optionally followed by a handle comment. The social workflow restores missing blocks but never unblocks anyone. Removing a DID from the variable stops enforcing it; unblock manually on Bluesky if appropriate.

To prevent future automatic follows of an account, use its stable DID in `unfollow_history`, not a handle-based list. Do not edit state during a concurrent scheduled write:

1. Resolve the handle to its DID (replace the example handle):

	```bash
	curl -fsS --get --data-urlencode 'handle=example.bsky.social' 'https://bsky.social/xrpc/com.atproto.identity.resolveHandle'
	```

2. Unfollow the account on Bluesky if it is currently followed. Editing state alone does not perform a live unfollow.
3. Add an entry to `unfollow_history.entries` in `state/social_state.json`
   using the resolved DID encoded as Base64 with a `b64:` prefix and the
   current Unix timestamp. For example, `printf '%s' 'did:plc:example' | base64`
   yields the part after the prefix:

	```json
	{"did": "b64:ZGlkOnBsYzpleGFtcGxl", "unfollowed_at": 1786064785, "reason": "manual_block"}
	```

4. Remove any matching entry from `follow_grace.entries`, then validate the JSON and run `./scripts/preflight-local.sh` before committing the state change. Handles can change; the guard compares DIDs.

Social checkpoints encode any string or key containing a DID, including post
URIs, to avoid accidental exact-DID search matches. The bot decodes these
values when reading state and requires the `"_did_encoding": "base64"`
marker. Base64 is reversible and older Git commits may still contain raw
identifiers.

## State and Quality Analysis

Git is the operational store for TJB's checkpoints and action receipts.
Repair invalid state in a new commit on top of current `main`, checking
Bluesky before retrying any action whose outcome is uncertain. An earlier
checkpoint can omit actions Bluesky has already accepted.

The posting workflow saves a pending record key, timestamp, text digest,
provider metadata and workflow run ID on main before sending. A failed
reservation stops publication. On startup the bot checks a pending key
against the signed-in account. A matching record restores its original
publication time, joke history, provider and tag rotation. Only an explicit
RecordNotFound clears an absent reservation. Other lookup failures or
mismatches stop posting for investigation. A saved run ID prevents a rerun
from publishing twice while its receipt is retained. Local invocations
without TJB_POSTING_RUN_ID use the existing direct send path.

The shared Git helper allows three attempts by default with five and ten
seconds of backoff. It retries recognised transient pull failures and failed
pushes. A rebase conflict stops publication. The next writer checks eligible recovery data before taking action.

### Backlog and recovery

Moderation joins the shared posting and social queue. The discovery delay
runs before acquiring the lock. Once a live writer holds it, the writer
checks out main, resolves an interrupted reservation, then pushes a capacity
reservation before account actions. Previews and dry runs skip this process.
Approved repost decisions retain their individual events and live checks.

| Work | Expire scheduled run at age | Minimum spacing | Limits |
|---|---|---|---|
| Joke | 2 hours | 3 hours | 6 publications per rolling 23 hours 45 minutes |
| Follows and likes | 90 minutes | 90 minutes | 20 follows, 10 likes and 6 joke replies per run |
| Discovery | 6 hours | 24 hours | At most 161 follows, subject to shared capacity |
| Reports | 4 hours | 2 hours | 6 acknowledgements per run |
| Unfollow | End of scheduled UTC month | One reservation per UTC month | Existing monthly action cap and pacing |

The posting window allows 15 minutes of scheduling variation between
corresponding slots on successive days. Seven jokes can therefore fall
within a 24-hour period. The three-hour minimum spacing still applies.

Age uses the original Actions run creation time, including on retries. A
missed schedule creates no catch-up entitlement. Spacing and rolling limits
also apply to live manual dispatches. The rolling 24-hour allowances are 200
follows across discovery and social processing, 40 likes, 12 joke replies
and 24 report acknowledgements. These are local anti-burst policies.
The first ledger uses observed counts from the existing dashboard history.
Subsequent reservations come from the writers themselves. A completed
checkpoint releases unused capacity. Interrupted batches conservatively
charge their full reservation. The next eligible scan can consider deferred
work within existing lookback and eligibility limits.

Each follow batch publishes deterministic record intentions. Pending
unfollows retain the original record keys. Later social runs verify those
records against Bluesky before recording outcomes. Like keys and live reply
thread checks continue to protect against duplicate writes.

On failed persistence the writer can upload a seven-day, unencrypted
checkpoint artefact. Only changed sections of public operational state are
eligible. Provider errors, credentials, session files, logs and the rest of
the workspace are excluded. The next live writer checks the previous run,
attempt, workflow, repository, main branch, SHA, archive digest and section
checksums. It accepts only unchanged bases or already-applied values and
validates all affected domains before publishing. Divergence or an
unverifiable download stops the writer for a fresh check on the next run.
When no artefact survives, the bot retains its reservation charges and uses
the available live reconciliation paths. No local recovery service is needed.

Operations shows recent skips, deferrals and recoveries, plus open
reservations. Dashboard and API usage each keep one pending refresh and
publish separate paths. Missing usage or activity monitoring does not
prevent collection of other metrics. Posting records provider responses,
including valid rejected candidates, and a separate best-effort step probes
providers without observations for 24 hours. The posting receipt is saved
before this step. Provider checks no longer have a dedicated schedule.

Use domain-scoped locked transactions for runtime state changes. Retain
confirmed action receipts, retry queues and notification checkpoints. Preserve
existing workflow entry points, environment settings, action caps and schedules
unless changing them is part of the task. Encoded joke bodies support duplicate
checks and keep plain joke text out of the stored history. Posting receipts
are retained indefinitely so older posts remain available for report lookup.
`posting.days_limit` controls only the duplicate check (730 days by default).
A joke becomes eligible again at the cutoff without deleting its receipt.

For a new instance with no operational checkpoints, run
`python -m thejokebot.state` from the installed project's checkout. This
creates the four empty domain files and refuses to run if any of them already
exists. Commit the new checkpoints before starting the instance's workflows.

| Location | Purpose |
|---|---|
| `state/posting_state.json` | Posting history and provider/tag rotation. |
| `state/social_state.json` | Interaction checkpoints, follow grace and unfollow history. |
| `state/moderation_state.json` | Report and deletion checkpoints. |
| `state/operations.json` | Writer reservations, rolling charges and recent recovery events. |
| `state/provider_health_state.json` | Provider health counters. |
| `resources/jokebot_denylist.json` | Permanent joke exclusions. |
| `resources/jokebot_jokebook.json` | Offline joke fallback. |

Treat posting telemetry, posting and provider-health checkpoints, dashboard
metrics JSON and dashboard rendering as one contract. Changes to this contract
require producer-to-collector tests and local desktop and mobile dashboard
verification.

### Local Sonar analysis

Install `sonar-scanner` on each development machine (on macOS, run
`brew install sonar-scanner`). Copy the four public Sonar settings from
[.env.example](../.env.example) into the ignored `.env` and set `SONAR_TOKEN`
there or in the environment. Replace any old placeholder project key.
Exported values take precedence. Never print the token or pass it on the
command line.

Run `./scripts/preflight-local.sh` before rebasing and pushing. It generates
fresh application coverage, checks that the coverage source resolves to this
checkout, then runs SonarScanner and checks unresolved issues on the same
branch. Missing prerequisites, scanner errors, a failed quality gate, an
unavailable issue count or any unresolved issue stop preflight.

The local Sonar step considers outgoing commits, staged and unstaged changes
and untracked files that Git has not ignored. Workflow YAML under
`.github/workflows/` and accompanying Markdown alone skip local Sonar.
Changes to scripts called by workflows still trigger it. If the branch has
no upstream, preflight runs the scan because it cannot rule out outgoing
code. The documentation-only exception above still applies.

The `python_tests` workflow independently checks the pushed revision.
Keep automatic Sonar analysis disabled. The
[scanner configuration](../sonar-project.properties) controls first-party
scope and excludes dashboard code from Python coverage. See the
[Sonar quality workflow](../.github/skills/sonar-quality/SKILL.md) for
diagnosis and remediation.
