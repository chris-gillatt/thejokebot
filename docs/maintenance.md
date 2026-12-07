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
supported Python runtime and the SDK constraint on Python 3.15. See the
[log-review register](log-review-register.md) for upstream warning and access
decisions with their own review triggers.

## CodeQL observations

The initial [CodeQL triage](https://github.com/chris-gillatt/thejokebot/commit/88a5bc86)
records the original investigation and regressions.

| Finding | Disposition |
|---|---|
| `py/file-not-closed` in [state locks](../src/thejokebot/state_store.py) | Accepted scanner finding. `ExitStack` owns the handles, and regression tests exercise cleanup after successful and failed acquisitions, consumer failures and unlock failures. |
| `py/exit-from-finally` in the [posting checkpoint](../src/thejokebot/commands/post_joke.py) | Accepted scanner finding. The return belongs to a lambda. A regression test covers propagation of the original exception and preservation of the checkpoint and failure telemetry. |
| `py/empty-except` in [starter-pack attribution](../src/thejokebot/commands/starter_pack_attribution.py) | Observed in the 6 December 2026 local scan. Reassess during the next CodeQL review. |

The agent handling the relevant change owns re-triage when the code or the
underlying evidence changes. The accepted findings are scoped to the behaviour
above. Queries and findings remain enabled.
