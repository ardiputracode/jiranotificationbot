---
name: codebase-guide
description: "Use when implementing features, fixing bugs, refactoring, or navigating the jira notification bot repository. Consult verified module boundaries, existing implementation patterns, and configured checks before substantial changes. Not for UI redesign, Git commit/push authorization, or process guidance."
---

# Codebase Guide

> Last verified against commit `b1070d4` on 2026-12-07.

## Project Overview

Jira notification bot: a Python program that polls Jira and sends new-ticket, assignment, and mention notifications to Mattermost, Discord, and Microsoft Teams. Single package `jirabot/` with `main.py` as the entrypoint. Cache format and event IDs stay backward compatible with the previous version (no migration); message text and payload shapes are locked by golden-string tests. See `README.md` for setup and `docs/plans/jirabot-rewrite.md` for the rewrite plan.

## Technology Stack

Python 3.13/3.14 (CI matrix), standard library only plus `requests>=2.31,<3`, `python-dotenv>=1.0,<2`, `tzdata>=2024.1` (versions pinned in `requirements.txt`). Jira REST API v3 for identity/user lookup/issue search; incoming webhooks for Mattermost, Discord, Teams. Tests use stdlib `unittest`; CI runs `compileall` too.

## Project Structure

- `main.py` — entrypoint; configures UTF-8 console, calls `jirabot.app.run`
- `jirabot/__init__.py` — package marker
- `jirabot/app.py` — polling loop, `Runtime` state, scanner order and windows
- `jirabot/config.py` — `load_settings()`, frozen `Settings`, env validation
- `jirabot/cache.py` — per-platform JSON dedup cache, atomic write, 2000-entry cap
- `jirabot/errors.py` — `InvalidDataError`, `RECORD_ERRORS`, `require_*` guards
- `jirabot/jira_api.py` — Jira REST client, `safe_request`, ADF parsing, JQL escaping
- `jirabot/formatting.py` — message templates and Teams mention payload facts (golden-string tested)
- `jirabot/senders.py` — per-platform webhook delivery with cache check and error isolation
- `jirabot/scanners.py` — Tickets/Assignments/Mentions scanners and mention stats
- `jirabot/logging_utils.py` — `debug_print`, `log_record_error` (no secrets leaked)
- `tests/` — `support.py` (`BotHarness`, `make_settings`, `BASE_ENV`), `test_parity.py` (`OfflineTestCase`), `test_fixes.py`, `fixtures/legacy_cache.json`
- `.github/workflows/tests.yml` — push/PR, Ubuntu/Windows × 3.13/3.14

## Architecture

Startup builds one immutable `Settings` from env (`.env` via `python-dotenv` when no explicit env map is passed), validates Jira identity, resolves each target email to an accountId, then loops: every 45 seconds run all three scanners sequentially, sleeping and clearing the console between cycles. Each scanner computes its query window from its own last successful scan (min 1 hour, max 336 hours). `Runtime` holds only mutable state (`user_accounts`, `last_success` per scanner). One failed scanner or destination never stops the others; invalid Jira records are skipped without aborting the scan.

## Important Modules

| Module | Responsibility |
|---|---|
| `app.py` | Polling loop, `run_poll_cycle`, `window_hours`, scanner sequence |
| `config.py` | `load_settings`, `Settings`, env var parsing and validation |
| `cache.py` | `load_cache`, `save_cache` (atomic `.tmp` + `os.replace`), `add_to_cache`, `notification_cache_status` |
| `jira_api.py` | `safe_request`, `check_user_identity`, `resolve_target_users`, `fetch_issues`, ADF helpers, `format_wib` |
| `scanners.py` | `get_recent_tickets`, `get_recent_assignments`, `get_recent_mentions`, per-event notify functions |
| `senders.py` | `send_to_mattermost/discord/teams`, `deliver_notification` (per-destination isolation) |
| `formatting.py` | `ticket_message`, `assignment_message`, `mention_message_*`, `build_teams_mention_payload`, `teams_text`, `teams_link` |
| `errors.py` | `InvalidDataError`, `RECORD_ERRORS`, `require_mapping/list/text` |

## Application Data Flow

Verified execution path (startup): `main.py` → `app.run` → `config.load_settings` → `jira_api.check_user_identity` (`/rest/api/3/myself`) → `jira_api.resolve_target_users` (`/rest/api/3/user/search` per email) → `Runtime` populated.

Verified execution path (one cycle): `app.run_poll_cycle` → `window_hours` per scanner → scanner (`scanners.get_recent_*`) → `jira_api.fetch_issues` (Jira `/rest/api/3/search/jql`, token-paginated) → `jira_api.process_issues` (per-record `RECORD_ERRORS` isolation) → per-event `notify_*` → `senders.deliver_notification` (per-destination try/except) → platform sender (`send_to_*`) → cache check (`cache.notification_cache_status`) → webhook POST (`safe_request`) → on success `cache.add_to_cache` (atomic write). Mention path additionally uses `jira_api.extract_mention_ids_from_adf` on ADF comment body, matching mention accountIds to configured account emails.

## Coding Conventions

- File header comment (Indonesian) on every source file: Tujuan / Tanggung jawab / Alur or Efek samping (`AGENTS.md` §2, mirrored in all `jirabot/` modules and `tests/`).
- Code comments and docstrings: Bahasa Indonesia. Identifiers, error messages, logs, user-facing text: English (`AGENTS.md` §1). Do not mix languages within one category.
- `Settings` is a frozen dataclass built once at startup; `Runtime` is the only mutable state holder. Do not add module-level mutable globals.
- Validate Jira payloads with `require_mapping`/`require_list`/`require_text` from `errors.py`; never put raw webhook URLs or tokens into error/log messages (`logging_utils.log_record_error`, `config.validate_http_url`).
- Every platform sender returns one of `"sent"`, `"cached"`, `"failed"`, `"disabled"`; `deliver_notification` isolates exceptions per destination and never swallows `KeyboardInterrupt`.
- Single source of truth for constants: `POLL_INTERVAL_SECONDS=45`, `STARTUP_DELAY_SECONDS=5`, `MAX_WINDOW_HOURS=336`, `DEFAULT_REQUEST_TIMEOUT=(5, 15)` (`app.py`, `config.py`).
- Cache event IDs unchanged: `KEY`, `KEY_assigned_@user_<ts>`, `KEY_comment_<id>_<email>`. Do not alter message text, emoji, fact order, Teams payload shape, or success HTTP statuses — golden-string tests lock them (`tests/test_fixes.py` `MessageGoldenTests`).
- One instance is an example, not a repo rule (`AGENTS.md` §4 DRY / R9). The frozen-`Settings`/mutable-`Runtime` split appears in one place; treat it as the local pattern, not a cross-repo mandate.

## Database Patterns

NOT PRESENT. No database or ORM. Dedup state lives in per-platform JSON cache files (`mattermost_cache.json`, `discord_cache.json`, `teams_cache.json`), atomic write, 2000 entries per category, all `.gitignore`d runtime state.

## API Patterns

Outbound: Jira REST API v3 (`/rest/api/3/myself`, `/rest/api/3/user/search`, `/rest/api/3/search/jql`) via `HTTPBasicAuth(email, api_token)` and `safe_request` (bounded retries for timeout/connection; HTTP 429 retried only when `Retry-After` holds valid seconds, capped at 60s; max 10 attempts). Inbound: Mattermost/Discord/Teams incoming webhooks (POST JSON). The Teams webhook is a Power Automate trigger receiving `{email, prefix, message}`; the flow assembles `[prefix] [@mention] [message]` for Teams, falling back to `[prefix] [message]` when `email` is empty (invalid emails normalize to `""` in the payload). `safe_request` applies `(5, 15)` connect/read timeout by default; callers may override. Pagination uses `nextPageToken`; repeated tokens raise `ValueError` instead of looping forever.

## Authentication and Security

Jira uses HTTP Basic Auth with `JIRA_EMAIL`/`JIRA_API_TOKEN`; identity is checked at startup before any scan. Required env vars: `JIRA_DOMAIN`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_USERS`. Optional: `NOTIFICATION_PLATFORMS` (defaults to all three; empty/unknown/invalid entries reject startup), per-platform `*_WEBHOOK_URL` (required only when platform is active), `JIRA_TO_DISCORD_IDS` (`@username:numeric_id` map, Discord only), `DEBUG` (`true` enables debug prints), `JIRA_PROJECTS` (retained for legacy `.env` compatibility, unused by code). `.env` is `.gitignore`d and never read by tests; `.env.example` is provided. Logs and errors avoid secrets (URLs/tokens excluded).

## Error Handling

`errors.InvalidDataError(ValueError)` for controlled, safe-to-display validation messages. `RECORD_ERRORS = (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError)` is the per-record isolation tuple; network errors (`requests.exceptions.RequestException`) are deliberately excluded so callers handle HTTP context separately. `jira_api.process_issues` skips invalid records and continues. `deliver_notification` catches `Exception` per destination, logs type only (no message that may carry a URL), and continues other platforms. `KeyboardInterrupt` is not caught by senders and stops the loop cleanly in `app.run`. Startup config failures print a safe message and return exit code 1.

## Testing Strategy

Offline `unittest` suite: `tests/test_parity.py` (ported legacy suite: `ConfigurationTests`, `JiraApiTests`, `ScannerTests`, `CycleTests`, `DeliveryTests`) and `tests/test_fixes.py` (regression + `MessageGoldenTests`). No `.env`, no real HTTP, no production cache. `tests/support.py` provides `BASE_ENV`, `make_settings`, `make_env`, and `BotHarness` facade; `OfflineTestCase` provides mock HTTP (`serve`/`response`) and capture helpers. Configured command: `python -B -m unittest discover -s tests -v`; CI also runs `python -m compileall -q jirabot main.py`. Add tests mirroring an existing test class; use golden strings for message/payload changes and `tests/fixtures/legacy_cache.json` shape for cache-compat tests.

## Development Workflow

Commands below were read from `requirements.txt`, `.github/workflows/tests.yml`, `main.py`, `jira bot.bat`, and `README.md`; they were not executed (R10).

- Install: `python -m pip install -r requirements.txt` (creates/uses `.venv` locally).
- Run tests: `python -B -m unittest discover -s tests -v`.
- Compile check: `python -m compileall -q jirabot main.py`.
- Run bot: `python main.py` or `jira bot.bat` (uses `.venv\Scripts\python.exe` when present, falls back to `python`, forwards exit code).
- Setup: copy `.env.example` to `.env`, fill Jira credentials and webhook URLs; never commit `.env`.

When editing, copy the nearest existing implementation as the reference (e.g. a new scanner mirrors `scanners.get_recent_tickets`; a new message template mirrors `formatting.ticket_message` and adds a `MessageGoldenTests` case), then run the test command and `compileall`.

## Feature Implementation Guide

1. Inspect: read `AGENTS.md` §1–5 (language, headers, conventions, review) and the module you will touch.
2. Edit: add/modify code in the single responsible module only; keep the Indonesian header + English identifiers/messages; use `require_*` guards and `RECORD_ERRORS` isolation; never log secrets.
3. Check: add or extend a test under `tests/` modeled on `tests/support.py` (`BotHarness`, `make_settings`) and `tests/test_parity.py` (`OfflineTestCase`, mock HTTP), then `python -B -m unittest discover -s tests -v` and `python -m compileall -q jirabot main.py`.
4. Avoid: changing notification text/payloads (breaks golden tests and parity), altering cache file names/categories/IDs (breaks legacy compat), adding mutable globals or a database, committing `.env` or `*_cache.json`.

## Debugging Guide

NOT PRESENT as a separate document. Debug via `DEBUG=true` (prints debug traces in senders), stdout log lines with emoji prefixes (`⚠️`, `❌`, `✅`, `🔎`, `📊`), and `cache.notification_cache_status` which distinguishes `cached`/`failed`/`pending`. One failed destination logs its error type and continues others; one invalid Jira record logs `record dilewati (reason)` and continues the scan.

## Common Pitfalls

- `NOTIFICATION_PLATFORMS` empty, containing unknown names, or trailing empty elements (`discord,`) rejects startup — an explicit platform list requires every selected platform's webhook (`config.parse_notification_platforms`).
- First scan after a long outage uses the full 336-hour window (higher Jira load/rate-limit risk); cache dedup holds back duplicates.
- `JIRA_PROJECTS` is accepted but unused; do not rely on it for filtering.
- Production `*_cache.json` files are runtime state, `.gitignore`d; overwriting or deleting them can trigger mass re-sends — back up before changes, never commit them.
- `__pycache__/` and `*.py[cod]` are generated and ignored; do not commit them.
- Message/emoji/whitespace drift breaks `MessageGoldenTests`; update golden assertions intentionally, not accidentally.
- `tzdata` is required for `Asia/Jakarta`; missing it raises a startup `ValueError` with an actionable message.
- Do not recommend or rely on deviating from validated behavior (e.g. disabling cache, skipping identity check) — that contradicts implemented guards.

## Important Files Reference

- `jirabot/config.py` — env var names and validation logic (patterns, not literal paths to edit).
- `jirabot/app.py` — `run`, `run_poll_cycle`, `window_hours`, scanner sequence (literal path to edit for loop/scan changes).
- `jirabot/scanners.py` — reference implementation for adding or changing a scanner.
- `jirabot/formatting.py` — reference implementation for message templates; golden-string contract.
- `jirabot/senders.py` — reference implementation for per-platform delivery and cache check.
- `jirabot/cache.py` — atomic cache write and 2000-entry cap (do not replace mechanism).
- `jirabot/errors.py` — `InvalidDataError`, `RECORD_ERRORS`, `require_*` (import from here for validation).
- `tests/support.py` — `BotHarness`, `make_settings`, `make_env`, `BASE_ENV` (reference for new tests); `OfflineTestCase` lives in `tests/test_parity.py`.
- `tests/test_fixes.py` — regression tests and `MessageGoldenTests` (reference for payload/text changes).
- `tests/fixtures/legacy_cache.json` — synthetic legacy cache shape for cache-compat tests.
- `.github/workflows/tests.yml` — configured CI command and matrix (defines checks, not run here).
- `requirements.txt` — dependency versions (`requests`, `python-dotenv`, `tzdata`).
- `README.md` — setup, env var table, cache behavior, test command.
- `AGENTS.md` — mandatory project coding guidelines (headers, language, conventions, review).
- `docs/plans/jirabot-rewrite.md` — design decisions, agreed bug fixes, out-of-scope items, risks.
- `docs/power-automate-teams-mention.md` — Power Automate flow setup for Teams @mention; documents the `{email, prefix, message}` payload contract.
- `CHANGELOG.md` — per-release added/fixed/improved items.

## AI Agent Instructions

- Read `AGENTS.md` §1–5 before editing any source file; headers and Indonesian comments are mandatory, not optional.
- Keep one responsibility per module; add code to the module that already owns the concern (do not spread logic across files).
- Model new code on the nearest existing implementation; cite the real file when copying.
- Validate Jira payloads with `require_*` from `jirabot/errors.py`; isolate errors per record and per destination.
- Never log or return webhook URLs, API tokens, or raw exception messages that may contain them.
- Do not change notification text/payloads, cache IDs, or cache file names without updating golden tests and checking `docs/plans/jirabot-rewrite.md` out-of-scope list.
- Treat `.env`, `*_cache.json`, and `__pycache__/` as never-committable; back up production cache before touching it.
- Run `python -B -m unittest discover -s tests -v` and `python -m compileall -q jirabot main.py` after changes (commands read from config, not run here).
- Link `AGENTS.md`, `README.md`, and `docs/plans/jirabot-rewrite.md` instead of duplicating them; references are not loaded automatically.
