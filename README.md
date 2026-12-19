# The Joke Bot

<p align="center"><img src="./images/jokebot_logo_transparent_bg.png" alt="The Joke Bot logo" width="240" /></p>

Posts dad jokes to [Bluesky](https://bsky.app/) and looks after the account through scheduled GitHub Actions. Explore the [public dashboard](https://chris-gillatt.github.io/thejokebot/) for posting, audience and operational trends.

## Status

Badges cover all 19 workflows maintained in this repository. GitHub-managed Copilot,
Dependabot update and dependency-graph jobs are also available in [Actions](https://github.com/chris-gillatt/thejokebot/actions).

### Tests and validation

| Workflow | Status |
|---|---|
| Python tests | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/python_tests.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/python_tests.yml/badge.svg" alt="Python tests" /></a> |
| Ruff quality | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/ruff_quality.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/ruff_quality.yml/badge.svg" alt="Ruff quality" /></a> |
| CodeQL | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/codeql.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/codeql.yml/badge.svg" alt="CodeQL" /></a> |
| Runtime configuration | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/validate_runtime_config.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/validate_runtime_config.yml/badge.svg" alt="Runtime configuration" /></a> |
| Unfollow ignore validation | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_validate_unfollow_ignore.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_validate_unfollow_ignore.yml/badge.svg" alt="Unfollow ignore validation" /></a> |
| Bluesky transport check | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_check_transport.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_check_transport.yml/badge.svg" alt="Bluesky transport check" /></a> |
| SonarCloud quality gate | <a href="https://sonarcloud.io/summary/overall?id=chris-gillatt_thejokebot"><img src="https://sonarcloud.io/api/project_badges/measure?project=chris-gillatt_thejokebot&amp;metric=alert_status" alt="SonarCloud quality gate" /></a> |

### Publishing and community

| Workflow | Status |
|---|---|
| Post jokes | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_post_joke.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_post_joke.yml/badge.svg" alt="Post jokes" /></a> |
| Dashboard | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_dashboard.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_dashboard.yml/badge.svg" alt="Dashboard" /></a> |
| Process reports | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_process_reports.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_process_reports.yml/badge.svg" alt="Process reports" /></a> |
| Review reposts | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_review_reposts.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_review_reposts.yml/badge.svg" alt="Review reposts" /></a> |
| Follows and likes | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_follows_and_likes.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_follows_and_likes.yml/badge.svg" alt="Follows and likes" /></a> |
| Follow fellows | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_follow_fellows.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_follow_fellows.yml/badge.svg" alt="Follow fellows" /></a> |
| Unfollow | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_unfollow.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_unfollow.yml/badge.svg" alt="Unfollow" /></a> |

### Starter packs

| Workflow | Status |
|---|---|
| Inspect starter packs | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_inspect_starter_packs.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_inspect_starter_packs.yml/badge.svg" alt="Inspect starter packs" /></a> |
| Manage starter pack | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_manage_starter_pack.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_manage_starter_pack.yml/badge.svg" alt="Manage starter pack" /></a> |
| Acknowledge starter packs | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_acknowledge_starter_packs.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/bluesky_acknowledge_starter_packs.yml/badge.svg" alt="Acknowledge starter packs" /></a> |

### Operations and automation

| Workflow | Status |
|---|---|
| Provider health | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/provider_health_check.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/provider_health_check.yml/badge.svg" alt="Provider health" /></a> |
| API usage report | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/api_usage_report.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/api_usage_report.yml/badge.svg" alt="API usage report" /></a> |
| Dependabot auto-merge | <a href="https://github.com/chris-gillatt/thejokebot/actions/workflows/dependabot-auto-merge.yml"><img src="https://github.com/chris-gillatt/thejokebot/actions/workflows/dependabot-auto-merge.yml/badge.svg" alt="Dependabot auto-merge" /></a> |

## What It Does

| Area | Behaviour |
|---|---|
| Jokes | Rotates through live joke providers and a bundled offline jokebook; avoids repeats within 730 days and fits rotated hashtags within Bluesky's post limit. |
| Community | Follows back, discovers fellow accounts through saved feeds and hashtags, likes replies and answers explicit tagged joke requests. Follows up to 10 liked/reposted content creators per social run and protects them from automatic unfollowing, alongside existing protections and a 90-day grace period. |
| Starter packs | A manual acknowledgement pilot baselines existing known memberships and previews a once-per-pack popular-joke quote; automatic thank-you posting is not enabled. |
| Moderation | A `#report` reply proposes a permanent joke denylist change for maintainer review; approved jokes are removed from the account. |
| Dashboard | Publishes six-hourly public account and engagement trends alongside operational health. Audience identifiers are excluded from published metrics. |

## Run Locally

Requires Python 3.14 or newer. Python 3.15.2 is the tested local and GitHub
Actions runtime.

On macOS, install the interpreter with Homebrew, then create a fresh virtual
environment from the repository root. Recreate an existing environment rather
than attempting to upgrade its Python interpreter in place:

```bash
brew install python@3.15
python3.15 --version  # Check the interpreter before creating the environment.
python3.15 -m venv .venv
.venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation --editable .
cp .env.example .env
```

Set `BLUESKY_USERNAME` and `BLUESKY_APP_PASSWORD` in the ignored `.env` file, then run `.venv/bin/thejokebot-post-joke`. This command posts live; use a test account for local experiments. `BLUESKY_DRY_RUN` applies to social actions, not joke posting.

Run `./scripts/preflight-local.sh` for the full local quality gate. For just the unit tests, run `./scripts/test-local.sh`. See the [operations guide](docs/operations.md) for configuration, commands, dashboard preview, workflows and safety procedures.

## Further Reading

- [MIT licence](LICENSE.md) for the code, documentation and bundled jokebook
- [Brand-use policy](BRAND.md) for The Joke Bot name, logo and cover artwork
- [Operations and configuration](docs/operations.md)
- [Changelog](CHANGELOG.md)
- [Open work and deferred proposals](https://github.com/chris-gillatt/thejokebot/issues)
- [Maintenance record](docs/maintenance.md)
- [Security policy](SECURITY.md)

Jokes are supplied by [icanhazdadjoke](https://icanhazdadjoke.com/api), [JokeAPI](https://jokeapi.dev), [GroanDeck](https://groandeck.com/api/v1/random), [Syrsly](https://www.syrsly.com/joke), [API Ninjas](https://api-ninjas.com/api/jokes) and the bundled jokebook.
