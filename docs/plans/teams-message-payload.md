# Teams notification as plain message via Power Automate

Status: approved

## Goal and done-criteria
- Change Teams delivery from Adaptive Card to plain message payload `{email, prefix, message}` sent to a Power Automate webhook, matching `main (2).py`.
- Three events (new ticket, assignment, mention) build prefix + HTML message like `main (2).py`.
- Mattermost and Discord remain unchanged.
- Offline tests pass: `python -B -m unittest discover -s tests -v`.
- English Power Automate setup documentation added at `docs/power-automate-teams-mention.md`.

## Out of scope
- Changing Mattermost or Discord payloads.
- Changing cache format, event ID format, or Jira scan logic.
- Supporting multiple mentions in a single notification.
- Changing `main.py`, `jira bot.bat`, or `.env.example` (variable `TEAMS_WEBHOOK_URL` already exists).

## Chosen design
- `jirabot/formatting.py`: added `teams_text`, `teams_link`, and `build_teams_mention_payload(email, prefix, message_html)` returning `{"email", "prefix", "message"}`; removed `build_teams_adaptive_card` and unused fact builders (`ticket_facts`, `assignment_facts`, `mention_facts`).
- `jirabot/senders.py`: changed `send_to_teams(settings, id_cache, email, prefix, message_html, cache_key, cache_file=None)` to build payload via `build_teams_mention_payload` and POST to `TEAMS_WEBHOOK_URL` (success statuses 200/202, save cache on success).
- `jirabot/scanners.py`: changed the three Teams calls in `notify_ticket`, `notify_assignment`, `notify_comment` to pass email, prefix, message_html instead of title/facts/url_link.
- `tests/`: fixed Teams-related assertions; replaced `test_teams_card_shape_is_unchanged`.
- `docs/power-automate-teams-mention.md`: English Power Automate setup guide.

## Alternatives considered
- Option A (chosen): replace Adaptive Card with Power Automate plain message payload, identical to `main (2).py`. Easy to verify against the reference file.
- Option B: keep Adaptive Card and add a separate Power Automate path. Rejected because user stated only Teams delivery changes, not two parallel paths.

## Interfaces and data changes
- `send_to_teams` signature changed from `(settings, id_cache, title, facts, url_link, ...)` to `(settings, id_cache, email, prefix, message_html, ...)`.
- HTTP payload to Teams changed from Adaptive Card JSON to `{"email": ..., "prefix": ..., "message": ...}`.
- Cache file and event ID format stay the same (`teams_cache.json`, `KEY`, `KEY_assigned_...`, `KEY_comment_...`).

## Tasks
- [x] 1. `jirabot/formatting.py` — add `teams_text`, `teams_link`, `build_teams_mention_payload`; remove Adaptive Card builders — verify: golden-string test for payload shape `{email, prefix, message}`.
- [x] 2. `jirabot/senders.py` — change `send_to_teams` to use `build_teams_mention_payload` and POST JSON to webhook — verify: delivery test checks JSON body and success status 200/202.
- [x] 3. `jirabot/scanners.py` — change the three Teams calls in notify_ticket/assignment/comment — verify: capture_delivery checks Teams arguments (email, prefix, message).
- [x] 4. `tests/test_parity.py` and `tests/test_fixes.py` — fix Teams assertions, replace Adaptive Card test — verify: `python -B -m unittest discover -s tests -v` passes all (95 tests OK).
- [x] 5. English Power Automate setup guide — verify: document exists and flow matches bot payload.

## Risks and open questions
1. Old `teams_cache.json` remains valid because event IDs do not change; no migration needed, dedup keeps working with the same IDs.
2. `test_teams_card_shape_is_unchanged` was replaced after `build_teams_adaptive_card` was removed.
3. Teams delivery only succeeds after the user creates a Power Automate flow and fills `TEAMS_WEBHOOK_URL` in `.env`; the bot does not create the flow automatically.
4. HTML in field `message` depends on Power Automate rendering it as HTML; if the flow treats it as plain text, tags like `<b>`/`<br>` will appear literally (documented in troubleshooting).
