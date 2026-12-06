# Copilot Instructions for The Joke Bot

## Language and Style
- Always use British English in prose, comments, commit messages, and documentation.
- Use US English only when required by programming syntax, API field names, protocol terms, or third-party interfaces.

## Change Discipline
- Prioritise focused, incremental changes that preserve the bot's existing behaviour unless a change request explicitly asks otherwise.
- Avoid speculative refactors.
- Capture out-of-scope ideas in `problem-statement.md` under a deferred backlog section rather than mixing them into active work.

## Changelog Policy
- Update [CHANGELOG.md](../CHANGELOG.md) in the same substantive commit as every meaningful non-documentation first-party change, including features, fixes, configuration, workflows and dependencies. Keep entries relevant to delivered changes; omit documentation-only updates, planning notes and prose-only agent/process guidance. For mixed changes, describe the delivered effect rather than listing accompanying documentation edits. Check this before committing and before declaring the task complete.
- Describe the delivered effect and breaking changes, group related work under actual commit dates, and keep the newest progress first. Never create or restore an `Unreleased` section. Preserve the retrospective pre-1.0.0 milestone versions, clearly distinguished from original release tags or package metadata; use verified package versions for actual releases. Link existing commits or issues when backfilling.
- Give every new dated section a heading in the form `## X.Y.Z - YYYY-MM-DD`; never fall back to date-only headings. Preserve the existing versioned historical month/year sections. Reuse the current section for additional work on the same actual commit date instead of assigning a new version per commit. On a new date, continue the latest milestone number with a major increment for breaking changes, minor for backwards-compatible features, or patch for fixes, performance, configuration, workflows and dependencies; reset lower components after a major/minor increment. Assess the combined changes when choosing a same-day milestone. Keep versions and dates ordered newest first, and verify both before completing or committing. Milestone numbers are not evidence of published releases: retain the explanatory distinction and do not invent tags or bump package metadata solely to match changelog labels.
- Omit routine automated state/metrics refreshes and issue-link-only commits. Author-filtered history is a starting point, not a reason to omit meaningful agent or Dependabot changes.

## Version Currency Policy
- For any newly introduced workflow element, GitHub Action, dependency, SDK, or tooling reference, always check and use the latest stable available version at implementation time.
- If the latest version is not used, include an explicit justification in the change notes (for example known vulnerability, incompatibility, upstream regression, or required temporary workaround).
- Treat unverified or stale versions as technical debt; do not introduce them by default.
- For non-documentation work, reuse a recorded completed first-party dependency check for 14 days across task starts and completion gates; do not repeat the broad audit or its opening prompt within that window. When missing or at least 14 days old, follow AGENTS.md's opening decision and check Python, npm and GitHub Actions against authoritative upstream sources or current Dependabot results. Skip dependency audits for docs-only changes. This does not waive implementation-time checks for newly introduced dependencies/tools or targeted investigation of applicable advisories and concrete compatibility failures.
- Update stale dependencies in a separate focused change, or record each deliberate exception with its current version, latest stable version, reason, and review trigger in `problem-statement.md`.
- An agreed dependency check aims to apply compatible available upgrades, not only inventory them. Use [the dependency-check skill](skills/dependency-check/SKILL.md); do not seek a second approval for routine compatible upgrades. Agree any necessary deferral with an explicit owner and a concrete review date or named work trigger.

## Git Commit Policy
- Use Conventional Commits for every commit subject line.
- Use `<type>(<scope>): <imperative summary>` or omit the scope with
  `<type>: <imperative summary>`. Aim for 50 characters and keep the full
  subject, including the prefix, within 72 characters.
- Leave a blank line after the subject and explain why the change is being
  made in the body. Wrap the body at 72 characters per line.
- Before pushing, review the actual message of every commit being pushed. Use
  `git log --format=%B @{upstream}..HEAD` to check the prefix, line lengths
  and rationale.
- When a commit resolves a tracked GitHub issue, include a closing keyword in the commit body (for example `Closes #38` or `Resolves #15`). This allows GitHub to automatically close the issue when the commit lands on the default branch.
- Keep unrelated changes in separate commits.
- Before any `git push`, run the relevant validation as a separate command, then sync with the remote (`git pull --rebase` unless there is a deliberate reason not to), and only then push. For docs-only changes, use the lightweight documentation review below instead of preflight or full CI gates. The bot's GitHub Actions workflows can update the branch while local checks run.
- Do not install or rely on a Git pre-push hook for validation; it makes the push operation stale and difficult to recover when automation updates the remote branch.

## Validation Expectations
- Docs-only changes, including prose-only agent instructions and process documentation, must not run tests, preflight, builds, code lint/type checks, coverage, CodeQL, Sonar or dependency audits. Do not install validation dependencies, manually dispatch full CI, or wait for full test/analysis gates solely for documentation. Review wording, links and formatting, confirm the diff is docs-only, and use `git diff --check`; omit changelog entries and retain the rebase/push sequence. Allow existing automatic docs-only CI skips.
- Changes to executable code, runtime configuration, workflows, dependency manifests/locks or dashboard application assets are not docs-only, even when accompanied by documentation. Run their normal relevant validation.
- Report which checks were run or deliberately skipped under the docs-only rule. For non-documentation work, report dependency currency alongside code validation, including any deferred upgrades and their recorded justification.
- Report what was verified and what could not be verified.
- Treat zero unresolved Sonar issues as a repository quality rule. A passing quality gate alone is insufficient; after analysis, verify that the unresolved issue total is exactly zero.
- Treat posting telemetry, [posting state](../state/posting_state.json),
  [provider health state](../state/provider_health_state.json), dashboard metrics
  JSON and dashboard rendering as one contract. Cover changes to this contract
  with producer-to-collector tests and local desktop and mobile dashboard
  verification.

## SonarQube Cloud Workflow
- Use the `sonar-quality` project skill for Sonar configuration, local scans, quality-gate failures, coverage import, and finding remediation.
- Keep `sonar-project.properties` as the scanner source of truth and keep automatic analysis disabled.
- Never expose `SONAR_TOKEN` or analyse `references/**`. When analysis is required for non-documentation work, require both a passing quality gate and the expected unresolved issue count; docs-only changes require no scan or coverage regeneration.
- Generate fresh Python coverage with `--cov=.` before scanning; an empty Cobertura `<source>` makes Sonar report 0% coverage.

## Terminal Command Workflow
- Avoid heredocs for shell commands and file generation to reduce interruption-related issues.
- Prefer temporary files inside `.agent-tmp/` for intermediate command input.
- Keep `.agent-tmp/` out of commits except for `.agent-tmp/.gitkeep`.
- For non-documentation work, use `./scripts/preflight-local.sh`, then `git pull --rebase`, then `git push`. For docs-only work, use lightweight documentation review and `git diff --check`, then rebase and push; do not run preflight or force full CI.

## References Directory Policy
- The `references/` directory contains read-only external resources (submodules, documentation, cookbooks).
- Never make changes to content within `references/`. All content is considered read-only.
- Dependabot refreshes the three registered reference-submodule pins weekly. The merge gate accepts their exact paths only, requires the existing checks and omits the Sonar requirement only for reference-only PRs, whose Python workflow skips tests, coverage and analysis. Mixed first-party changes retain full validation. Do not edit upstream content or add further automated reference updates without approval.
- Exclude `references/**` from every first-party test, coverage, lint, static-analysis, and editor-analysis configuration. Validate new quality tools against first-party files only.
- Only pull in updates from upstream sources. Changes should only flow in one direction: from upstream → local.
- Intentional pin updates are not content drift. If unintentional changes appear within submodules under `references/`, clear them using:
  - `git restore references/`
  - `git submodule update --init --recursive`
  - `git -C references/<submodule> clean -fd && git -C references/<submodule> reset --hard`
- If you detect drift in `references/`, reset to committed state before proceeding with other work.

## Problem Statement Workflow
- Keep `problem-statement.md` current as the source of truth for scope, decisions, risks, and deferred work.
- Add TODOs and out-of-scope items there as they arise.
- Do not use `problem-statement-example.md` as a working source file.
