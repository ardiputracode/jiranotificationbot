# Jira Notification Bot — modular rewrite
Status: implemented

## Goals and done-criteria
- Rewrite the bot as a `jirabot/` package with `main.py` as the entrypoint; polling flow, scanner order, and delivery identical to the old version.
- Notification text and payloads identical (ticket, assignment, mention) for Mattermost, Discord, and Teams.
- Cache 100% compatible: file names, categories, event ID format, JSON structure, 2,000-entry cap, and cwd-relative paths. The old cache is used directly without migration.
- `python -B -m unittest discover -s tests -v` passes and `python main.py` gets through startup validation.
- Every push and pull request runs the automated test suite in GitHub Actions; failing tests block merge when branch protection is enabled.

## Out of scope
- Changing wording, emoji, fact order, Adaptive Card, bot name/avatar, or success HTTP statuses.
- Replacing the cache mechanism, adding a database, or migrating the cache.
- Comment pagination, Teams connector migration, 5xx retries, and dry-run mode.
- Bringing the `codebase-guide` skill from the old project.
- Coverage threshold, pre-commit hook, and additional badges beyond the README.

## Chosen design
- Modules: `config`, `cache`, `logging_utils`, `jira_api`, `formatting`, `senders`, `scanners`, `app`.
- Immutable `Settings` is built once at startup and holds static values (including `discord_ids_map`, `display_timezone`, `cache_files`, `webhook_urls`); `Runtime` only stores changing state (`user_accounts`, `last_success` per scanner). No new mutable globals.
- Behavior constants are centralized: 45-second interval, 5-second delay, 336-hour maximum window, `(5, 15)` timeout.
- Messages are built in `formatting`, sent by `senders`; the Mattermost → Discord → Teams order and per-platform error isolation are preserved.
- Mention statistics and log text are preserved so the parity tests remain valid.

## Alternatives
- Keep a single `main.py`: lowest risk, but the rewrite goal is not achieved.
- `python -m jirabot` without `main.py`: cleaner, but breaks `jira bot.bat` and the old operating method.

## Tests and automation
- `tests/test_parity.py`: ported result of the 80 old tests, still mocks HTTP, does not read `.env`, and does not use the production cache.
- `tests/test_fixes.py`: regression for 1,600 truncation, polling window after an outage, 429 retry, and the assignment helper.
- `tests/fixtures/legacy_cache.json`: synthetic cache shaped like the real cache (no PII) to prove old IDs are not re-sent.
- `.github/workflows/tests.yml`: `push` + `pull_request` triggers, `ubuntu-latest`/`windows-latest` × Python 3.13/3.14 matrix, install `requirements.txt`, run `python -B -m unittest discover -s tests -v`, then `compileall`.
- The workflow uses no secrets; tests stay offline and deterministic. Badge status and branch protection are documented in the README (branch protection is configured manually on GitHub).

## Interface and data
- No cache/event ID schema changes: `KEY`, `KEY_assigned_@user_<ts>`, `KEY_comment_<id>_<email>`.
- Agreed bug fixes:
  1. Comment truncation uses a single 1,600-character threshold; the marker only appears when the text is actually truncated.
  2. The scanner window is computed from the last successful scan (min 1 hour, cap 336 hours), so a long outage does not miss events.
  3. `safe_request` handles HTTP 429 with `Retry-After` within limits; timeouts/connections stay as they are now.
  4. The assignment helper returns the assignee and time explicitly, not via implicit variables.
  5. `jira bot.bat` uses the script directory, not `C:\Jira Bot`.
- `.env` is never copied or read; `.env.example` is provided. Three cache files are copied to cwd so dedup continues.

## Tasks
- [x] 1. Baseline import & safeguards — copy source+tests from the zip (without `.env`), add `requirements.txt`, `.env.example`, `.gitignore`, `README.md` — verify: old suite passes.
- [x] 2. `config` + `cache` modules — move env validation and `cache_helper`; keep error messages, file names, and cap — verify: old configuration/cache tests pass.
- [x] 3. `jira_api` + `logging_utils` modules — `safe_request`, identity, user lookup, timestamp, ADF, `fetch_issues`, JQL escape — verify: HTTP/ADF/pagination tests pass.
- [x] 4. `formatting` module — text and facts builders for ticket/assignment/mention — verify: golden-string test per event and platform.
- [x] 5. `senders` module — payload, cache check, success statuses, isolation, 429 retry — verify: sender and retry tests.
- [x] 6. `scanners` + `app` modules — three scanners, mention statistics, loop, polling window fix — verify: cycle tests and outage scenario.
- [x] 7. Port tests + regression — adapt `tests/test_parity.py`, add `tests/test_fixes.py`, golden-string payloads, and synthetic legacy cache fixture — verify: full suite green.
- [x] 8. CI + documentation — add `.github/workflows/tests.yml` (push/PR, OS × Python matrix), README (setup, cache, how to test, badge), relative bat — verify: CI command run locally + YAML review.

## Implementation notes
- `jirabot/errors.py` was added so `InvalidDataError` and validation guards are shared without circular imports.
- The `main.py` entrypoint reconfigures stdout/stderr to UTF-8 so emoji logs do not fail on Windows consoles with legacy encoding.
- `safe_request` only retries 429 when the `Retry-After` header contains valid seconds; a 429 response without the header is still returned to the caller as in the old behavior.

## Risks and open questions
1. Cache is production state: copying/overwriting it incorrectly can trigger mass re-sends. Backup is mandatory; cache files are `.gitignore`d by default unless you want to store them in git.
2. The fixed polling window makes the first query after a long outage larger (max 336 hours), increasing load/rate limit; cache dedup holds back duplicates.
3. The old tests patch the `main` globals; refactoring to `Settings`/`Runtime` requires adaptation without reducing assertions.
4. Text parity is prone to drift in whitespace/emoji; mitigate with golden-string tests.
5. CI adds time (4 jobs, Windows slower); branch protection and badge must be enabled manually. The cache fixture must be synthetic so there is no PII in the repo.
