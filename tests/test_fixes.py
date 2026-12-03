"""
Tujuan: Mengunci perbaikan bug yang disepakati pada plan penulisan ulang.
Tanggung jawab: Menguji truncation komentar, jendela polling setelah outage,
retry HTTP 429, helper assignment eksplisit, dan kompatibilitas cache legacy.
Catatan: Semua tes offline; tidak memakai .env maupun cache produksi.
"""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from jirabot import app, cache, formatting, jira_api, scanners
from support import make_settings
from test_parity import OfflineTestCase

FIXTURES = Path(__file__).parent / "fixtures"


class FixRegressionTests(OfflineTestCase):
    """Regresi untuk bug yang diperbaiki dan kompatibilitas cache lama."""

    def test_window_hours_uses_last_success_and_caps_at_limit(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(app.window_hours(self.runtime, "Tickets", now), 336)
        self.runtime.last_success["Tickets"] = now - timedelta(seconds=30)
        self.assertEqual(app.window_hours(self.runtime, "Tickets", now), 1)
        self.runtime.last_success["Tickets"] = now - timedelta(hours=10)
        self.assertEqual(app.window_hours(self.runtime, "Tickets", now), 11)
        self.runtime.last_success["Tickets"] = now - timedelta(hours=400)
        self.assertEqual(app.window_hours(self.runtime, "Tickets", now), 336)

    def test_poll_cycle_uses_window_since_last_success(self):
        now = datetime.now(timezone.utc)
        self.runtime.last_success["Tickets"] = now - timedelta(hours=5, seconds=1)
        with patch.object(jira_api, "check_user_identity", return_value=True), \
                patch.object(jira_api, "resolve_target_users", return_value=True), \
                patch.object(scanners, "get_recent_tickets") as tickets, \
                patch.object(scanners, "get_recent_assignments") as assignments, \
                patch.object(scanners, "get_recent_mentions") as mentions:
            self.bot.run_poll_cycle()
        self.assertEqual(tickets.call_args.args[2], 6)
        self.assertEqual(assignments.call_args.args[2], 336)
        self.assertEqual(mentions.call_args.args[2], 336)

    def test_retry_after_is_honored_and_capped(self):
        limited = self.response(status=429, headers={"Retry-After": "2"})
        success = self.response(status=200)
        self.serve(limited, success)
        self.assertIs(self.bot.safe_request("POST", "https://example.invalid", max_retries=3), success)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.sleep.call_args.args[0], 2)

        self.sleep.reset_mock()
        self.serve(self.response(status=429, headers={"Retry-After": "600"}), success)
        self.assertIs(self.bot.safe_request("POST", "https://example.invalid", max_retries=2), success)
        self.assertEqual(self.sleep.call_args.args[0], 60)

    def test_comment_display_only_marks_text_above_limit(self):
        short = "a" * formatting.COMMENT_DISPLAY_LIMIT
        long = "b" * (formatting.COMMENT_DISPLAY_LIMIT + 1)
        self.assertEqual(formatting.display_comment(short), short)
        self.assertEqual(formatting.display_comment(long),
                         long[:formatting.COMMENT_DISPLAY_LIMIT] + " ... (More details in Jira)")

    def test_comment_message_does_not_mark_1200_characters_as_truncated(self):
        _, discord, _ = self.capture_delivery()
        text = "x" * 1200
        comment = self.comment()
        comment["body"]["content"][0]["content"] = [
            {"type": "mention", "attrs": {"id": "id-b", "text": "@B"}},
            {"type": "text", "text": text},
        ]
        self.bot.notify_comment(comment, "TEST-1", "Summary",
                                datetime.now(timezone.utc) - timedelta(hours=1), self.bot.target_accounts())
        self.assertIn(text, discord.call_args.args[2])
        self.assertNotIn("More details in Jira", discord.call_args.args[2])

    def test_assignment_helper_returns_assignee_and_time_explicitly(self):
        created = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        histories = [
            None,
            {"created": created, "items": [None, {"field": "status", "to": "Done"}]},
            {"created": created, "items": [{"field": "assignee", "to": "id-b"}]},
        ]
        email, raw_time, parsed = scanners._latest_assignment(
            histories, {"id-b": "b@example.invalid"}, "TEST-1"
        )
        self.assertEqual(email, "b@example.invalid")
        self.assertEqual(raw_time, created)
        self.assertIsNotNone(parsed.tzinfo)

    def test_assignment_helper_skips_invalid_payload(self):
        # History rusak dilewati; helper tidak boleh menghentikan scan issue lain.
        self.assertIsNone(scanners._latest_assignment(
            [{"created": "bad", "items": []}, None], {}, "TEST-1"
        ))
        self.assertIsNone(scanners._latest_assignment([], {}, "TEST-1"))

    def test_legacy_fixture_prevents_resend_on_every_platform(self):
        fixture = FIXTURES / "legacy_cache.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        self.settings = make_settings(notification_platforms=frozenset({"mattermost", "discord", "teams"}))
        with patch.object(cache, "load_cache", wraps=self.real_load_cache):
            for platform in ("mattermost", "discord", "teams"):
                for category, event_ids in data.items():
                    self.send_for_test(platform, str(fixture), event_ids[0], category)
        self.request.assert_not_called()
        self.cache_save.assert_not_called()
        self.assertEqual(json.loads(fixture.read_text(encoding="utf-8")), data)

    def test_disabled_platform_does_not_need_webhook(self):
        self.settings = make_settings(
            notification_platforms=frozenset({"discord"}),
            webhook_urls={"mattermost": "", "discord": "https://discord.example.invalid/hook", "teams": ""},
        )
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        self.serve(self.response(status=204))
        self.assertEqual(self.bot.send_to_mattermost("TEST-1", "message", cache.CACHE_KEY_TICKETS), "disabled")
        self.assertEqual(self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS), "sent")
        self.assertEqual(self.request.call_count, 1)


class MessageGoldenTests(unittest.TestCase):
    """Golden string untuk memastikan teks dan payload tidak berubah."""

    def test_ticket_messages_are_unchanged(self):
        message = formatting.ticket_message(
            "@a", "https://jira.example.invalid/browse/TEST-1", "Dummy summary",
            "27 Oct 2026, 08:02 WIB",
        )
        self.assertEqual(message, (
            ":new: New ticket created by @a\n"
            "- https://jira.example.invalid/browse/TEST-1 - Dummy summary\n"
            "- 27 Oct 2026, 08:02 WIB"
        ))

    def test_assignment_message_keeps_trailing_space_after_to(self):
        message = formatting.assignment_message(
            "@b", "https://jira.example.invalid/browse/TEST-1", "Dummy summary",
            "27 Oct 2026, 08:02 WIB",
        )
        self.assertIn("assigned to \n", message)

    def test_mention_messages_escape_per_platform(self):
        mattermost = formatting.mention_message_mattermost(
            "@b", "Author", "https://jira.example.invalid/browse/TEST-1?focusedCommentId=100",
            "Dummy summary", "Commented at", "27 Oct 2026, 08:02 WIB", "line1\nhello _world_ *bold*",
        )
        self.assertIn('> "line1\n> hello _world_ *bold*"', mattermost)
        discord = formatting.mention_message_discord(
            "<@456>", "Author", "https://jira.example.invalid/browse/TEST-1?focusedCommentId=100",
            "Dummy summary", "Commented at", "27 Oct 2026, 08:02 WIB", "hello _world_ *bold*",
        )
        self.assertIn("_*hello \\_world\\_ \\*bold\\**_", discord)
        self.assertIn("<@456> was mentioned", discord)

    def test_teams_card_shape_is_unchanged(self):
        facts = [{"title": "Key:", "value": "TEST-1"}]
        card = formatting.build_teams_adaptive_card("🆕 New Jira Ticket Created", facts, "https://jira.invalid")
        self.assertEqual(card["type"], "message")
        content = card["attachments"][0]["content"]
        self.assertEqual(card["attachments"][0]["contentType"], "application/vnd.microsoft.card.adaptive")
        self.assertEqual(content["version"], "1.4")
        self.assertEqual(content["body"][1], {"type": "FactSet", "facts": facts})
        self.assertEqual(content["actions"][0], {
            "type": "Action.OpenUrl", "title": "View in Jira", "url": "https://jira.invalid",
        })


if __name__ == "__main__":
    unittest.main()
