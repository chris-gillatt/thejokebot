# Repository agent instructions

- Use British English in prose, comments, commit messages and documentation. Follow programming syntax, API fields and third-party interfaces where required.
- Keep changes focused and preserve existing behaviour unless the task calls for a change. Track agreed deferred work in [GitHub Issues](https://github.com/chris-gillatt/thejokebot/issues).
- For GitHub issues, pull requests and repository metadata, use the GitHub API or `gh` CLI. Do not use a browser for these tasks. If API access fails, retry or report the access problem.
- When Bluesky omits data, preserve uncertainty. Skip unavailable items where independent work can continue safely. Keep incomplete reads and failed verification visible, and reconcile uncertain writes before retrying.
- Treat committed runtime checkpoints as operational data. Repair them forward on top of current `main`, reconciling uncertain actions with Bluesky before retrying. Never restore an earlier checkpoint or rewrite history to recover runtime state.
- Protect credentials and account data. Follow the publication and storage boundaries in the [operations guide](docs/operations.md) and use the [log-review skill](.github/skills/runner-log-review/SKILL.md) when reviewing runner logs.
- Treat upstream material under `references/` as read-only and exclude it from first-party validation and analysis. The [operations guide](docs/operations.md#local-setup-and-validation) covers routine upstream pin refreshes.

## Dependency check cadence

- For non-documentation implementation, first read the [dependency-check record](docs/maintenance.md#dependency-check). A completed check is reusable for 14 days across task starts and completion gates. Honour any explicitly agreed deferral recorded there before applying the routine audit trigger below.
- If no completed check is recorded or it is 14 days old or older, ask "Shall we do a dependency check first?" and wait for the user's decision before investigation, planning or implementation. An agreed check includes applying compatible upgrades as a separate validated change, using [the dependency-check skill](.github/skills/dependency-check/SKILL.md).
- Record completion date, scope, evidence and exceptions. An attempted or partial audit does not reset the date. For date-only records, use Asia/Singapore calendar dates; a check dated 15 November is next due on 29 November.
- Check newly introduced dependencies, Actions, SDKs and tooling against the latest stable upstream versions at implementation time. Record a concrete reason when retaining another version. Investigate applicable advisories and compatibility failures without restarting the broad audit.
- Agree an explicit owner and a concrete review date or named work trigger for any deferred check or upgrade. Documentation-only work remains exempt from dependency audits and executable validation.

## Commit messages

- Use Conventional Commits with an imperative subject, using `<type>: <summary>` or `<type>(<scope>): <summary>`. Aim for 50 characters and cap the full subject at 72.
- Leave a blank line, then explain why the change is needed in a body wrapped at 72 characters. Keep unrelated changes in separate commits.
- Before pushing, verify the actual written messages with `git log --format=%B @{upstream}..HEAD`.

## Changelog policy

- Update [CHANGELOG.md](CHANGELOG.md) in the same substantive commit as every meaningful non-documentation first-party change. Describe the delivered effect and consequential reasoning. Omit routine automated state or metrics refreshes, issue-link-only commits, planning notes and documentation-only changes.
- Every dated changelog section must retain a version heading in the form `## X.Y.Z - YYYY-MM-DD`; preserve existing historical month/year headings. Never add a date-only section. Extend an existing section for the same commit date; for a new date, continue the version sequence using a major increment for breaking changes, minor for backwards-compatible features, or patch for fixes, performance, configuration, workflows and dependencies. These are changelog milestones unless an actual release is verified: do not invent release tags or change package metadata solely to match them. Check chronological and version ordering before completing the change.
- Use actual commit dates, newest first, and preserve the pre-1.0.0 retrospective milestones. Backfill decision rationale under its original verified milestone with links to the supporting commits or issues. Never create or restore an `Unreleased` section.

## Validation and delivery

- For documentation-only changes, review text and links, confirm only documentation changed and run `git diff --check`. Skip dependency audits, executable validation, tool installation and manually dispatched full CI.
- For other changes, run `./scripts/preflight-local.sh` as a separate step before rebasing and pushing. Preserve the 90% overall first-party Python coverage floor and 95% changed executable line coverage. Require a successful local CodeQL scan with zero findings. Follow the [Sonar quality skill](.github/skills/sonar-quality/SKILL.md) when working on Sonar. Preflight runs Sonar for changes outside workflow definitions and documentation. Both the quality gate and zero-unresolved-issues check must pass before pushing.
- Before pushing, sync with the latest remote branch using `git pull --rebase`. After pushing, verify the remote SHA and monitor required checks for non-documentation changes. Use the normal direct-to-`main` workflow unless a PR is requested. Keep validation separate from Git pre-push hooks.
- Use the [operations guide](docs/operations.md#local-setup-and-validation) for dashboard, telemetry and workflow verification. Report what was verified and any limits. Keep routine successful validation summaries out of GitHub issues and comments unless requested.

## Completing issue work

- When committing work for a GitHub issue, include its number in the substantive commit message before pushing (for example, `Closes #126` when the work fully resolves it). Verify the message with `git log -1 --format=%B` before pushing. Do not leave the issue link to a later empty commit.
- When the work is complete and applicable checks pass, verify that the linked issue is closed as completed. Close it with `gh issue close` if GitHub leaves it open, then verify its state through the API. Leave an issue open when work remains or the user asks for it.
