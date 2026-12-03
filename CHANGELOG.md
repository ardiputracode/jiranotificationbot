# Changelog

## 2026-12-03

### Added
- `jirabot/` package split into `config`, `cache`, `jira_api`, `formatting`, `senders`, `scanners`, and `app` modules, with `main.py` kept as the entrypoint.
- Jira REST API v3 client with identity checks, user lookup by email, ADF parsing, token-based pagination, and JQL escaping.
- Per-platform cache deduplication with atomic writes and a 2,000-entry cap per category.
- Offline test suite covering configuration, Jira responses, scanners, senders, cache behavior, message payloads, and regression fixes.
- GitHub Actions workflow running the test suite and `compileall` on Ubuntu and Windows with Python 3.13 and 3.14.
- Setup documentation, `.env.example`, dependency list, and a `jira bot.bat` that runs from its own directory.

### Fixed
- Comment truncation uses a single 1,600-character threshold; the truncation marker appears only when text is actually cut.
- Scanner windows are computed from the last successful scan (minimum 1 hour, maximum 336 hours), so long outages do not miss events.
- HTTP 429 responses with a valid `Retry-After` header are retried with a bounded delay.
- The assignment helper returns the matched assignee and timestamp explicitly instead of relying on loop-scoped variables.
- The entrypoint reconfigures stdout and stderr to UTF-8 so emoji logs do not crash on Windows consoles with legacy encoding.
- `jira bot.bat` runs through `.venv\Scripts\python.exe` when the virtual environment exists and falls back to `python`, so project dependencies resolve without manual activation; it also forwards the process exit code.

### Improved
- Record-level and destination-level failures are isolated, so one invalid issue or failed webhook does not stop other scans or platforms.
- Jira responses, ADF content, timestamps, cache schema, and JQL input are validated, and logs avoid exposing webhook secrets or raw HTTP exception messages.
- Notification text, payloads, event IDs, cache file names, cache categories, and success HTTP statuses remain compatible with the previous implementation.
- The rewrite plan documents the chosen design, completed tasks, implementation notes, and remaining risks.

### Compatibility
- Existing cache files can be used without migration; production cache files remain excluded from Git and should be backed up before deployment.
