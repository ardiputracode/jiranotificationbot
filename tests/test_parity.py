"""
Tujuan: Menjaga paritas perilaku bot hasil penulisan ulang dengan versi lama.
Tanggung jawab: Menguji konfigurasi, klien Jira, scanner, pengiriman, cache,
loop polling, dan routing platform secara offline.
Catatan: Tes tidak memuat .env, tidak menghubungi layanan asli, dan tidak
memakai cache produksi.
"""

import io
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
from unittest.mock import Mock, call, patch

import requests

from jirabot import config as config_module
from jirabot import __version__, app, cache, jira_api, scanners, senders
from jirabot.config import PLATFORM_WEBHOOKS, load_settings
from support import BotHarness, make_env, make_settings
from jirabot.app import Runtime

PREFERRED_TEMP = Path(tempfile.gettempdir()) / "opencode"


class OfflineTestCase(unittest.TestCase):
    """Basis tes offline: stdout, sleep, HTTP, dan cache produksi selalu diisolasi."""

    def setUp(self):
        self.output = io.StringIO()
        self.start_patch(patch("sys.stdout", self.output))
        self.settings = make_settings()
        self.runtime = Runtime()
        self.runtime.user_accounts.update({
            "a@example.invalid": "id-a", "b@example.invalid": "id-b",
        })
        self.bot = BotHarness(self)
        self.sleep = self.start_patch(patch("time.sleep"))
        self.request = self.start_patch(patch.object(
            requests, "request", side_effect=AssertionError("Live HTTP is forbidden in tests")
        ))
        self.real_load_cache = cache.load_cache
        self.real_save_cache = cache.save_cache
        self.cache_load = self.start_patch(patch.object(
            cache, "load_cache", side_effect=AssertionError("Tracked cache reads are forbidden")
        ))
        self.cache_save = self.start_patch(patch.object(
            cache, "save_cache", side_effect=AssertionError("Tracked cache writes are forbidden")
        ))

    def start_patch(self, patcher):
        """Aktifkan patcher dan pastikan selalu dihentikan setelah tes."""
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def response(self, data=None, status=200, headers=None):
        """Bangun respons HTTP palsu dengan JSON, status, dan header terkontrol."""
        result = Mock(status_code=status)
        result.json.return_value = data
        result.headers = headers or {}
        return result

    def serve(self, *responses):
        """Tentukan urutan respons (atau exception) untuk request berikutnya."""
        self.request.side_effect = list(responses)

    def ticket(self, key="TEST-1"):
        """Contoh issue tiket baru dengan reporter target."""
        return {"key": key, "fields": {
            "summary": "Dummy summary",
            "created": datetime.now(timezone.utc).isoformat(),
            "reporter": {"accountId": "id-a", "emailAddress": "a@example.invalid"},
        }}

    def history(self, account_id="id-b"):
        """Contoh satu history changelog berisi perubahan assignee."""
        return {"id": "history-1", "created": datetime.now(timezone.utc).isoformat(),
                "items": [{"field": "assignee", "to": account_id}]}

    def comment(self, comment_id="100"):
        """Contoh komentar ADF yang me-mention pengguna b."""
        return {
            "id": comment_id, "created": datetime.now(timezone.utc).isoformat(),
            "author": {"displayName": "Author"},
            "body": {"type": "doc", "content": [{"type": "paragraph", "content": [
                {"type": "mention", "attrs": {"id": "id-b", "text": "@B"}},
                {"type": "text", "text": "Please check"},
            ]}]},
        }

    def capture_delivery(self):
        """Ganti ketiga sender dengan mock untuk memeriksa routing/argumen."""
        return (
            self.start_patch(patch.object(senders, "send_to_mattermost")),
            self.start_patch(patch.object(senders, "send_to_discord")),
            self.start_patch(patch.object(senders, "send_to_teams")),
        )

    def send_for_test(self, platform, cache_file=None, event_id="TEST-1", cache_key=None):
        """Kirim satu event melalui sender platform dengan path cache opsional."""
        cache_key = cache_key or cache.CACHE_KEY_TICKETS
        if platform == "mattermost":
            return self.bot.send_to_mattermost(event_id, "message", cache_key, cache_file)
        if platform == "discord":
            return self.bot.send_to_discord(event_id, "message", cache_key, cache_file)
        return self.bot.send_to_teams(event_id, "", "", "", cache_key, cache_file)

    def notify_all_event_types(self):
        """Kirim satu tiket, satu assignment, dan satu mention untuk uji routing."""
        issue = self.ticket()
        history = self.history()
        issue["changelog"] = {"histories": [history]}
        cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
        self.bot.notify_ticket(issue)
        self.bot.notify_assignment(issue, cutoff, self.bot.target_accounts())
        self.bot.notify_comment(self.comment(), issue["key"], issue["fields"]["summary"],
                                cutoff, self.bot.target_accounts())
        return history


class ConfigurationTests(OfflineTestCase):
    def test_normalizes_domain_and_builds_mapping(self):
        settings = load_settings(make_env(JIRA_DOMAIN="https://jira.example.invalid/"))
        self.assertEqual(settings.jira_domain, "https://jira.example.invalid")
        self.assertEqual(dict(settings.discord_ids_map), {"@a": "123", "@b": "456"})
        self.assertEqual(settings.display_timezone.utcoffset(datetime(2026, 1, 1)), timedelta(hours=7))
        self.request.assert_not_called()

    def test_rejects_missing_credentials(self):
        for name in ("JIRA_DOMAIN", "JIRA_EMAIL", "JIRA_API_TOKEN"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                load_settings(make_env(**{name: ""}))

    def test_rejects_bad_domain_without_leaking_value(self):
        for value in ("jira.invalid", "ftp://jira.invalid", "https://jira.invalid:bad",
                      "https://user:secret@jira.invalid", "https://jira.invalid?token=secret",
                      "https://jira.invalid/#secret", "https://jira.invalid/bad path"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as raised:
                    load_settings(make_env(JIRA_DOMAIN=value))
                self.assertNotIn("secret", str(raised.exception))
                self.assertNotIn(value, str(raised.exception))

    def test_rejects_bad_emails(self):
        for overrides in ({"JIRA_EMAIL": "not-email"}, {"JIRA_USERS": ""},
                          {"JIRA_USERS": "a@example.invalid,broken"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                load_settings(make_env(**overrides))

    def test_rejects_bad_discord_mapping(self):
        for value in ("a:123", "@a:no", "@a:", "@a:0", "@a:123,", "@a:123,@a:456"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_settings(make_env(JIRA_TO_DISCORD_IDS=value))

    def test_empty_mapping_is_allowed(self):
        settings = load_settings(make_env(JIRA_TO_DISCORD_IDS=""))
        self.assertEqual(dict(settings.discord_ids_map), {})

    def test_one_active_destination_is_enough(self):
        for platform in PLATFORM_WEBHOOKS:
            with self.subTest(platform=platform):
                settings = load_settings(make_env(NOTIFICATION_PLATFORMS=platform))
                self.assertEqual(settings.notification_platforms, {platform})

    def test_no_active_destination_is_rejected(self):
        with self.assertRaises(ValueError):
            load_settings({})

    def test_bad_webhook_is_rejected_without_leaking_secret(self):
        for platform, name in config_module.PLATFORM_WEBHOOKS.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as raised:
                    load_settings(make_env(NOTIFICATION_PLATFORMS=platform, **{name: "invalid-fake-secret"}))
                self.assertNotIn("fake-secret", str(raised.exception))

    def test_missing_timezone_has_actionable_error(self):
        with patch.object(config_module, "ZoneInfo", side_effect=config_module.ZoneInfoNotFoundError):
            with self.assertRaisesRegex(ValueError, "tzdata"):
                load_settings(make_env())

    def test_absent_platform_setting_defaults_to_all(self):
        settings = load_settings(make_env(NOTIFICATION_PLATFORMS=None))
        self.assertEqual(settings.notification_platforms, frozenset(PLATFORM_WEBHOOKS))

    def test_platform_names_are_case_insensitive_trimmed_and_deduplicated(self):
        settings = load_settings(make_env(NOTIFICATION_PLATFORMS=" Mattermost , DISCORD, discord "))
        self.assertEqual(settings.notification_platforms, {"mattermost", "discord"})

    def test_each_selected_platform_requires_its_webhook(self):
        for platform, name in config_module.PLATFORM_WEBHOOKS.items():
            for value in ("", " "):
                with self.subTest(platform=platform, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        load_settings(make_env(NOTIFICATION_PLATFORMS=platform, **{name: value}))

    def test_unselected_webhooks_and_discord_mapping_are_ignored(self):
        settings = load_settings(make_env(
            NOTIFICATION_PLATFORMS="mattermost",
            DISCORD_WEBHOOK_URL="invalid-fake-secret",
            TEAMS_WEBHOOK_URL="invalid-fake-secret",
            JIRA_TO_DISCORD_IDS="invalid-unused-mapping",
        ))
        self.assertEqual(settings.notification_platforms, {"mattermost"})
        self.assertEqual(dict(settings.discord_ids_map), {})
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_shared_active_cache_paths_are_rejected_without_reading_them(self):
        for path in ("discord_cache.json", "./discord_cache.json", str(Path("teams_cache.json").resolve())):
            with self.subTest(path=path), patch.dict(config_module.PLATFORM_CACHE_FILES, {"mattermost": path}):
                with self.assertRaisesRegex(ValueError, "cache berbeda"):
                    load_settings(make_env(NOTIFICATION_PLATFORMS="mattermost,discord,teams"))
        self.cache_load.assert_not_called()
        self.cache_save.assert_not_called()

    def test_old_mattermost_cache_environment_setting_is_ignored(self):
        settings = load_settings(make_env(
            NOTIFICATION_PLATFORMS="mattermost,discord,teams",
            MATTERMOST_CACHE_FILE="discord_cache.json",
        ))
        self.assertEqual(dict(settings.cache_files), {
            "mattermost": "mattermost_cache.json",
            "discord": "discord_cache.json",
            "teams": "teams_cache.json",
        })


class JiraApiTests(OfflineTestCase):
    def test_safe_request_defaults_timeout_even_when_none(self):
        self.serve(self.response(), self.response())
        self.bot.safe_request("GET", "https://example.invalid")
        self.bot.safe_request("GET", "https://example.invalid", timeout=None)
        for request_call in self.request.call_args_list:
            self.assertEqual(request_call.kwargs["timeout"], (5, 15))

    def test_safe_request_preserves_explicit_timeout(self):
        self.serve(self.response())
        self.bot.safe_request("GET", "https://example.invalid", timeout=3)
        self.assertEqual(self.request.call_args.kwargs["timeout"], 3)

    def test_network_retries_are_bounded_and_do_not_log_secrets(self):
        for error_type in (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            with self.subTest(error_type=error_type):
                self.request.reset_mock()
                self.sleep.reset_mock()
                self.request.side_effect = error_type("https://example.invalid/fake-secret")
                with self.assertRaises(error_type):
                    self.bot.safe_request("POST", "https://example.invalid/fake-secret", max_retries=2, delay=1)
                self.assertEqual(self.request.call_count, 2)
                self.sleep.assert_called_once_with(1)
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_http_errors_without_retry_after_are_not_retried(self):
        response = self.response(status=429)
        self.serve(response)
        self.assertIs(self.bot.safe_request("GET", "https://example.invalid"), response)
        self.request.assert_called_once()

    def test_identity_requires_successful_valid_response(self):
        cases = [(self.response({"accountId": "bot-id"}), True),
                 (self.response({}, status=401), False), (self.response({}, status=403), False),
                 (self.response([]), False), (self.response({}), False),
                 (self.response({"accountId": "bot-id", "active": False}), False)]
        for response, expected in cases:
            with self.subTest(expected=expected, response=response):
                self.serve(response)
                self.assertIs(self.bot.check_user_identity(), expected)

    def test_identity_handles_invalid_json_and_exhausted_network_retries(self):
        bad_json = self.response()
        bad_json.json.side_effect = ValueError("fake-secret")
        self.serve(bad_json)
        self.assertFalse(self.bot.check_user_identity())
        for error_type in (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            self.request.side_effect = error_type("fake-secret")
            self.assertFalse(self.bot.check_user_identity())
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_lookup_selects_exact_email_not_first_result(self):
        self.serve(self.response([
            {"accountId": "wrong", "emailAddress": "other@example.invalid"},
            {"accountId": "correct", "emailAddress": "A@example.invalid"},
        ]))
        self.assertEqual(self.bot.get_account_id_from_email("a@example.invalid"), "correct")
        self.assertEqual(self.request.call_args.kwargs["params"], {"query": "a@example.invalid"})

    def test_lookup_accepts_one_result_with_hidden_email(self):
        self.serve(self.response([{"accountId": "correct"}]))
        self.assertEqual(self.bot.get_account_id_from_email("a@example.invalid"), "correct")

    def test_lookup_rejects_ambiguous_invalid_or_inactive_users(self):
        for users in ([], {}, [None], [{"accountId": None}],
                      [{"accountId": "wrong", "emailAddress": "other@example.invalid"}],
                      [{"accountId": "a"}, {"accountId": "b"}],
                      [{"accountId": "a", "active": False}],
                      [{"accountId": "a", "emailAddress": "a@example.invalid"},
                       {"accountId": "b", "emailAddress": "a@example.invalid"}]):
            with self.subTest(users=users):
                self.serve(self.response(users))
                self.assertIsNone(self.bot.get_account_id_from_email("a@example.invalid"))

    def test_lookup_handles_http_json_and_network_errors(self):
        bad_json = self.response()
        bad_json.json.side_effect = ValueError("fake-secret")
        for response in (self.response(status=403), bad_json):
            self.serve(response)
            self.assertIsNone(self.bot.get_account_id_from_email("a@example.invalid"))
        self.request.side_effect = requests.exceptions.Timeout("fake-secret")
        self.assertIsNone(self.bot.get_account_id_from_email("a@example.invalid"))
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_failed_lookup_is_retried_without_shifting_recipients(self):
        self.runtime.user_accounts.clear()
        with patch.object(jira_api, "get_account_id_from_email", side_effect=[None, "id-b", "id-a"]) as lookup:
            self.assertFalse(self.bot.resolve_target_users())
            self.assertEqual(self.runtime.user_accounts, {"b@example.invalid": "id-b"})
            self.assertEqual(self.bot.target_accounts(), {})
            self.assertTrue(self.bot.resolve_target_users())
            self.assertEqual([item.args[1] for item in lookup.call_args_list],
                             ["a@example.invalid", "b@example.invalid", "a@example.invalid"])
        self.assertEqual(self.bot.target_accounts(),
                         {"a@example.invalid": "id-a", "b@example.invalid": "id-b"})

    def test_duplicate_account_ids_do_not_allow_polling(self):
        self.runtime.user_accounts.update({
            "a@example.invalid": "id-a", "b@example.invalid": "id-a",
        })
        self.assertEqual(self.bot.target_accounts(), {})
        self.assertFalse(self.bot.resolve_target_users())
        self.assertEqual(self.runtime.user_accounts, {})

    def test_scanners_never_search_with_empty_or_failed_ids(self):
        for values in ({}, {"a@example.invalid": None, "b@example.invalid": None},
                       {"a@example.invalid": "id-a"}):
            with self.subTest(values=values):
                self.runtime.user_accounts.clear()
                self.runtime.user_accounts.update(values)
                for scanner in (self.bot.get_recent_tickets, self.bot.get_recent_assignments,
                                self.bot.get_recent_mentions):
                    self.assertFalse(scanner(1))
        self.request.assert_not_called()

    def test_timestamp_variants_and_wib(self):
        for value in ("2026-10-27T01:02:03.123+0000", "2026-10-27T01:02:03+00:00",
                      "2026-10-27T01:02:03Z", "2026-10-27T08:02:03+0700"):
            with self.subTest(value=value):
                parsed = self.bot.parse_jira_timestamp(value)
                self.assertTrue(self.bot.format_wib(parsed).endswith("08:02 WIB"))
        for value in (None, 123, "", "invalid", "2026-10-27T01:02:03"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.bot.parse_jira_timestamp(value)

    def test_issue_pagination_and_request_defaults(self):
        self.serve(self.response({"issues": [self.ticket("TEST-1")], "isLast": False, "nextPageToken": "page-2"}),
                   self.response({"issues": [self.ticket("TEST-2")], "isLast": True}))
        issues, complete = self.bot.fetch_issues("dummy", "summary", "Test", expand="changelog")
        self.assertTrue(complete)
        self.assertEqual([issue["key"] for issue in issues], ["TEST-1", "TEST-2"])
        self.assertEqual(self.request.call_args.kwargs["params"]["nextPageToken"], "page-2")
        for request_call in self.request.call_args_list:
            self.assertEqual(request_call.kwargs["timeout"], (5, 15))
            self.assertEqual(request_call.kwargs["params"]["expand"], "changelog")

    def test_failed_page_preserves_partial_results_but_not_completion(self):
        self.serve(self.response({"issues": [self.ticket()], "isLast": False, "nextPageToken": "page-2"}),
                   self.response(status=503))
        issues, complete = self.bot.fetch_issues("dummy", "summary", "Test")
        self.assertFalse(complete)
        self.assertEqual(len(issues), 1)

    def test_invalid_search_responses_are_not_success(self):
        for data in ([], {}, {"issues": None}, {"issues": {}}, {"issues": [], "isLast": "false"},
                     {"issues": [], "isLast": False}, {"issues": [], "isLast": False, "nextPageToken": 1}):
            with self.subTest(data=data):
                self.serve(self.response(data))
                self.assertFalse(self.bot.fetch_issues("dummy", "summary", "Test")[1])
        bad_json = self.response()
        bad_json.json.side_effect = ValueError("fake-secret")
        self.serve(bad_json)
        self.assertFalse(self.bot.fetch_issues("dummy", "summary", "Test")[1])
        self.request.side_effect = requests.exceptions.ConnectionError("fake-secret")
        self.assertFalse(self.bot.fetch_issues("dummy", "summary", "Test")[1])
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_repeated_page_token_stops_instead_of_looping(self):
        response = self.response({"issues": [], "isLast": False, "nextPageToken": "repeat"})
        self.serve(response, response)
        self.assertFalse(self.bot.fetch_issues("dummy", "summary", "Test")[1])
        self.assertEqual(self.request.call_count, 2)


class ScannerTests(OfflineTestCase):
    def test_bad_tickets_do_not_prevent_valid_ticket_delivery(self):
        mattermost, discord, teams = self.capture_delivery()
        missing_date = self.ticket("BAD-DATE")
        missing_date["fields"]["created"] = None
        self.serve(self.response({"issues": [None, {"key": "BAD", "fields": None}, missing_date,
                                             self.ticket("GOOD-1")], "isLast": True}))
        self.assertTrue(self.bot.get_recent_tickets(1))
        self.assertEqual(discord.call_count, 1)
        self.assertEqual(discord.call_args.args[1], "GOOD-1")
        self.assertEqual(discord.call_args.args[3:], (cache.CACHE_KEY_TICKETS, "discord_cache.json"))
        self.assertEqual(teams.call_args.args[1], "GOOD-1")
        self.assertIn("BAD-DATE", self.output.getvalue())
        self.assertIn("timestamp", self.output.getvalue())

    def test_extreme_timestamp_does_not_prevent_next_issue(self):
        _, discord, _ = self.capture_delivery()
        bad_time = self.ticket("BAD-TIME")
        bad_time["fields"]["created"] = "9999-12-31T23:59:59+00:00"
        self.bot.process_issues([bad_time, self.ticket("GOOD-1")], self.bot.notify_ticket)
        discord.assert_called_once()
        self.assertEqual(discord.call_args.args[1], "GOOD-1")

    def test_hidden_reporter_email_uses_resolved_id(self):
        _, discord, teams = self.capture_delivery()
        issue = self.ticket()
        issue["fields"]["reporter"]["emailAddress"] = None
        self.bot.notify_ticket(issue)
        self.assertIn("<@123>", discord.call_args.args[2])
        self.assertEqual(teams.call_args.args[3], "🆕 New ticket created by")

    def test_unknown_reporter_uses_name_not_fake_mention(self):
        _, discord, teams = self.capture_delivery()
        issue = self.ticket()
        issue["fields"]["reporter"] = {"displayName": "Reporter Name"}
        self.bot.notify_ticket(issue)
        self.assertIn("created by Reporter Name", discord.call_args.args[2])
        self.assertNotIn("@N/A", discord.call_args.args[2])
        self.assertIn("Reporter Name", teams.call_args.args[3])

    def test_invalid_history_and_items_do_not_hide_valid_assignment(self):
        _, discord, teams = self.capture_delivery()
        issue = self.ticket()
        history = self.history()
        history["items"].insert(0, None)
        issue["changelog"] = {"histories": [history, None, {"items": []}]}
        self.serve(self.response({"issues": [{"key": "BAD", "fields": None}, issue], "isLast": True}))
        self.assertTrue(self.bot.get_recent_assignments(1))
        expected_id = f"TEST-1_assigned_@b_{history['created']}"
        self.assertEqual(discord.call_args.args[1], expected_id)
        self.assertIn("<@456>", discord.call_args.args[2])
        self.assertEqual(teams.call_args.args[1], expected_id)
        self.assertEqual(discord.call_args.args[3], cache.CACHE_KEY_ASSIGNMENTS)

    def test_assignment_still_selects_one_latest_matching_event(self):
        _, discord, _ = self.capture_delivery()
        issue = self.ticket()
        issue["changelog"] = {"histories": [self.history("id-a"), self.history("id-b")]}
        self.bot.notify_assignment(issue, datetime.now(timezone.utc) - timedelta(hours=1),
                                   self.bot.target_accounts())
        discord.assert_called_once()
        self.assertIn("assigned_@b_", discord.call_args.args[1])

    def test_bad_comments_and_adf_do_not_prevent_next_comment(self):
        _, discord, teams = self.capture_delivery()
        issue = self.ticket()
        bad_date = self.comment("bad-date")
        bad_date["created"] = None
        bad_adf = self.comment("bad-adf")
        bad_adf["body"]["content"] = None
        bad_text = self.comment("bad-text")
        bad_text["body"]["content"][0]["content"][1]["text"] = 123
        issue["fields"]["comment"] = {"comments": [None, bad_date, bad_adf, bad_text, self.comment()]}
        self.serve(self.response({"issues": [None, issue], "isLast": True}))
        self.assertTrue(self.bot.get_recent_mentions(1))
        discord.assert_called_once()
        self.assertEqual(discord.call_args.args[1], "TEST-1_comment_100_b@example.invalid")
        self.assertEqual(discord.call_args.args[3], cache.CACHE_KEY_MENTIONS)
        self.assertEqual(teams.call_args.args[1], discord.call_args.args[1])

    def test_old_comment_with_recent_edit_is_selected_by_mentions_scan(self):
        now = datetime.now(timezone.utc)
        comment = self.comment()
        comment["created"] = (now - timedelta(hours=2)).isoformat()
        comment["updated"] = (now - timedelta(minutes=5)).isoformat()
        comment["updateAuthor"] = {"displayName": "Editor"}
        issue = self.ticket()
        issue["fields"]["comment"] = {"comments": [comment]}
        self.serve(self.response({"issues": [issue], "isLast": True}))
        self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
        with patch.object(senders, "send_to_mattermost") as mattermost, \
                patch.object(senders, "send_to_discord") as discord, \
                patch.object(senders, "send_to_teams") as teams:
            self.assertTrue(self.bot.get_recent_mentions(1))
            for sender in (mattermost, discord, teams):
                sender.assert_called_once()
                self.assertEqual(sender.call_args.args[1], "TEST-1_comment_100_b@example.invalid")
            expected_time = self.bot.format_wib(self.bot.parse_jira_timestamp(comment["updated"]))
            for sender in (mattermost, discord):
                self.assertIn(f"Updated at: {expected_time}", sender.call_args.args[2])
                self.assertIn("was mentioned by **Editor**", sender.call_args.args[2])
                self.assertNotIn("Commented at:", sender.call_args.args[2])
            self.assertIn(f"Updated at: {expected_time}", teams.call_args.args[4])
            self.assertIn("was mentioned by <b>Editor</b>", teams.call_args.args[4])
        self.assertIn('updated >= "-1h"', self.request.call_args.kwargs["params"]["jql"])

    def test_comment_without_update_time_keeps_creation_time_and_author(self):
        _, discord, teams = self.capture_delivery()
        now = datetime.now(timezone.utc)
        for updated in ("missing", None):
            with self.subTest(updated=updated):
                discord.reset_mock()
                teams.reset_mock()
                comment = self.comment()
                if updated is None:
                    comment["updated"] = None
                comment["updateAuthor"] = {"displayName": "Not the author"}
                self.bot.notify_comment(comment, "TEST-1", "Summary", now - timedelta(hours=1),
                                        self.bot.target_accounts())
                discord.assert_called_once()
                expected_time = self.bot.format_wib(self.bot.parse_jira_timestamp(comment["created"]))
                self.assertIn(f"Commented at: {expected_time}", discord.call_args.args[2])
                self.assertIn("was mentioned by **Author**", discord.call_args.args[2])
                self.assertIn(f"Commented at: {expected_time}", teams.call_args.args[4])

    def test_comment_update_cutoff_and_equal_creation_time(self):
        _, discord, teams = self.capture_delivery()
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=1)
        for created, updated, expected in (
            (now - timedelta(hours=3), now - timedelta(hours=2), False),
            (now - timedelta(hours=3), None, False),
            (now - timedelta(hours=2), cutoff, True),
            (now, now, True),
        ):
            with self.subTest(created=created, updated=updated):
                discord.reset_mock()
                teams.reset_mock()
                comment = self.comment()
                comment["created"] = created.isoformat()
                if updated is not None:
                    comment["updated"] = updated.isoformat()
                self.bot.notify_comment(comment, "TEST-1", "Summary", cutoff, self.bot.target_accounts())
                self.assertEqual(discord.call_count, int(expected))
                self.assertEqual(teams.call_count, int(expected))
                if created == updated:
                    self.assertIn("Commented at:", discord.call_args.args[2])

    def test_invalid_update_time_does_not_hide_next_comment(self):
        _, discord, _ = self.capture_delivery()
        issue = self.ticket()
        invalid = []
        for index, value in enumerate(("", "not-a-date", "2026-10-28T10:00:00", 123, {})):
            comment = self.comment(f"bad-{index}")
            comment["updated"] = value
            invalid.append(comment)
        issue["fields"]["comment"] = {"comments": [*invalid, self.comment()]}
        self.bot.notify_mentions(issue, datetime.now(timezone.utc) - timedelta(hours=1),
                                 self.bot.target_accounts())
        discord.assert_called_once()
        self.assertEqual(discord.call_args.args[1], "TEST-1_comment_100_b@example.invalid")

    def test_edited_comment_without_editor_falls_back_to_author(self):
        _, discord, _ = self.capture_delivery()
        now = datetime.now(timezone.utc)
        comment = self.comment()
        comment["created"] = (now - timedelta(hours=2)).isoformat()
        comment["updated"] = now.isoformat()
        self.bot.notify_comment(comment, "TEST-1", "Summary", now - timedelta(hours=1),
                                self.bot.target_accounts())
        self.assertIn("was mentioned by **Author**", discord.call_args.args[2])
        self.assertIn("Updated at:", discord.call_args.args[2])

    def test_mentions_use_exact_ids_in_nested_adf_nodes_only(self):
        _, discord, _ = self.capture_delivery()
        comment = self.comment()
        comment["body"] = {"type": "doc", "attrs": {"id": "id-a"}, "content": [
            {"type": "paragraph", "content": [
                {"type": "text", "text": "id-a id-b"},
                {"type": "mention", "attrs": {"id": "id-a-other", "text": "id-a"}},
                {"type": "inlineCard", "attrs": {"url": "https://example.invalid/id-a"}},
            ]},
            {"type": "blockquote", "content": [comment["body"]["content"][0]]},
            {"type": "mention", "attrs": {"id": "id-b", "text": "@B again"}},
        ]}
        self.bot.notify_comment(comment, "TEST-1", "Summary",
                                datetime.now(timezone.utc) - timedelta(hours=1), self.bot.target_accounts())
        discord.assert_called_once()
        self.assertEqual(discord.call_args.args[1], "TEST-1_comment_100_b@example.invalid")

    def test_plain_text_account_id_is_not_a_mention(self):
        _, discord, teams = self.capture_delivery()
        comment = self.comment()
        comment["body"]["content"][0]["content"] = [{"type": "text", "text": "id-b"}]
        self.bot.notify_comment(comment, "TEST-1", "Summary",
                                datetime.now(timezone.utc) - timedelta(hours=1), self.bot.target_accounts())
        discord.assert_not_called()
        teams.assert_not_called()

    def test_edited_mentions_preserve_legacy_cache_and_do_not_resend_after_more_edits(self):
        temp_parent = str(PREFERRED_TEMP) if PREFERRED_TEMP.is_dir() else None
        a_id = "TEST-1_comment_100_a@example.invalid"
        b_id = "TEST-1_comment_100_b@example.invalid"
        now = datetime.now(timezone.utc)
        comment = self.comment()
        comment["created"] = (now - timedelta(hours=2)).isoformat()
        comment["updated"] = (now - timedelta(minutes=5)).isoformat()
        nodes = comment["body"]["content"][0]["content"]
        a_mention = {"type": "mention", "attrs": {"id": "id-a", "text": "@A"}}
        nodes.insert(0, a_mention)
        real_load, real_save = self.real_load_cache, self.real_save_cache
        with tempfile.TemporaryDirectory(prefix="jirabot-edited-mentions-", dir=temp_parent) as directory, \
                patch.object(cache, "load_cache", wraps=real_load), \
                patch.object(cache, "save_cache", wraps=real_save):
            paths = {platform: str(Path(directory) / f"{platform}.json") for platform in PLATFORM_WEBHOOKS}
            for path in paths.values():
                real_save({cache.CACHE_KEY_MENTIONS: [a_id], cache.CACHE_KEY_TICKETS: ["TEST-1"]}, path)
            self.settings = make_settings(
                notification_platforms=frozenset(PLATFORM_WEBHOOKS), cache_files=paths
            )
            self.serve(self.response(status=200), self.response(status=204), self.response(status=202))
            cutoff = now - timedelta(hours=1)
            self.bot.notify_comment(comment, "TEST-1", "Summary", cutoff, self.bot.target_accounts())
            self.assertEqual(self.request.call_count, 3)
            self.assertIn("@b was mentioned", self.request.call_args_list[0].kwargs["json"]["text"])
            self.assertIn("<@456>", self.request.call_args_list[1].kwargs["json"]["content"])
            for path in paths.values():
                self.assertEqual(real_load(path), {
                    cache.CACHE_KEY_MENTIONS: [a_id, b_id], cache.CACHE_KEY_TICKETS: ["TEST-1"],
                })
            # Scan berulang, edit typo, hapus B, lalu tambahkan B kembali.
            for index, content in enumerate((nodes, nodes + [{"type": "text", "text": "Typo fixed"}],
                                             [a_mention], nodes)):
                comment["updated"] = (now + timedelta(seconds=index)).isoformat()
                comment["body"]["content"][0]["content"] = content
                self.bot.notify_comment(comment, "TEST-1", "Summary", cutoff, self.bot.target_accounts())
            self.assertEqual(self.request.call_count, 3)

    def test_edited_mention_retries_only_the_destination_that_failed(self):
        temp_parent = str(PREFERRED_TEMP) if PREFERRED_TEMP.is_dir() else None
        now = datetime.now(timezone.utc)
        comment = self.comment()
        comment["created"] = (now - timedelta(hours=2)).isoformat()
        comment["updated"] = now.isoformat()
        event_id = "TEST-1_comment_100_b@example.invalid"
        real_load, real_save = self.real_load_cache, self.real_save_cache
        with tempfile.TemporaryDirectory(prefix="jirabot-mention-retry-", dir=temp_parent) as directory, \
                patch.object(cache, "load_cache", wraps=real_load), \
                patch.object(cache, "save_cache", wraps=real_save):
            paths = {platform: str(Path(directory) / f"{platform}.json") for platform in PLATFORM_WEBHOOKS}
            self.settings = make_settings(
                notification_platforms=frozenset(PLATFORM_WEBHOOKS), cache_files=paths
            )
            self.serve(self.response(status=200), self.response(status=503),
                       self.response(status=202), self.response(status=204))
            cutoff = now - timedelta(hours=1)
            self.bot.notify_comment(comment, "TEST-1", "Summary", cutoff, self.bot.target_accounts())
            self.assertEqual(self.request.call_count, 3)
            self.assertEqual(real_load(paths["discord"]), {})
            self.bot.notify_comment(comment, "TEST-1", "Summary", cutoff, self.bot.target_accounts())
            self.assertEqual(self.request.call_count, 4)
            self.assertEqual(self.request.call_args.args[1], "https://discord.example.invalid/webhook/fake-secret")
            for path in paths.values():
                self.assertEqual(real_load(path), {cache.CACHE_KEY_MENTIONS: [event_id]})

    def test_mention_summary_distinguishes_issues_comments_recipients_and_destinations(self):
        issue = self.ticket()
        two_recipients = self.comment("101")
        two_recipients["body"]["content"][0]["content"].append(
            {"type": "mention", "attrs": {"id": "id-a", "text": "@A"}}
        )
        old = self.comment("old")
        old["created"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        plain = self.comment("plain")
        plain["body"] = {"type": "doc", "content": [{"type": "text", "text": "id-b"}]}
        bad = self.comment("bad")
        bad["created"] = None
        issue["fields"]["comment"] = {"comments": [self.comment(), two_recipients, old, plain, bad]}
        invalid_issue = self.ticket("BAD-1")
        invalid_issue["fields"]["comment"] = None
        self.start_patch(patch.object(cache, "load_cache", side_effect=lambda path: (
            {cache.CACHE_KEY_MENTIONS: ["TEST-1_comment_100_b@example.invalid"]}
            if path == "discord_cache.json" else {}
        )))
        saved = self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response({"issues": [issue, self.ticket("EMPTY-1"), invalid_issue], "isLast": True}),
                   self.response(status=200), self.response(status=204), self.response(status=503),
                   self.response(status=503), self.response(status=202))
        self.assertTrue(self.bot.get_recent_mentions(1))
        output = self.output.getvalue()
        self.assertIn("🏁 Mentions: 3 issue hasil pencarian Jira.", output)
        self.assertIn("Komentar: 5 diperiksa, 2 dengan mention target, 1 di luar rentang waktu, "
                      "1 tanpa mention target, 1 tidak valid.", output)
        self.assertIn("Pasangan komentar–penerima: 3.", output)
        self.assertIn("Discord (Mentions): 1 terkirim, 1 sudah tercache, 1 gagal.", output)
        self.assertIn("Teams (Mentions): 2 terkirim, 0 sudah tercache, 1 gagal.", output)
        self.assertIn("1 issue tidak valid; komentarnya tidak dapat diperiksa.", output)
        self.assertNotIn("Mattermost (Mentions)", output)
        self.assertEqual(self.request.call_count, 6)  # Satu GET, lima POST.
        self.assertEqual(saved.call_count, 3)

    def test_mention_summary_resets_each_scan_and_reports_zero_results(self):
        issue = self.ticket()
        issue["fields"]["comment"] = {"comments": [self.comment()]}
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response({"issues": [issue], "isLast": True}), self.response(status=204),
                   self.response({"issues": [], "isLast": True}))
        self.settings = make_settings(notification_platforms=frozenset({"discord"}))
        self.assertTrue(self.bot.get_recent_mentions(1))
        self.assertIn("Discord (Mentions): 1 terkirim, 0 sudah tercache, 0 gagal.", self.output.getvalue())
        self.output.seek(0)
        self.output.truncate()
        self.assertTrue(self.bot.get_recent_mentions(1))
        output = self.output.getvalue()
        self.assertIn("🏁 Mentions: 0 issue hasil pencarian Jira.", output)
        self.assertIn("Komentar: 0 diperiksa, 0 dengan mention target, 0 di luar rentang waktu, "
                      "0 tanpa mention target, 0 tidak valid.", output)
        self.assertIn("Pasangan komentar–penerima: 0.", output)
        self.assertIn("Discord (Mentions): 0 terkirim, 0 sudah tercache, 0 gagal.", output)
        self.assertNotIn("Teams (Mentions)", output)

    def test_mention_summary_labels_partial_issue_search(self):
        issue = self.ticket()
        issue["fields"]["comment"] = {"comments": [self.comment()]}
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response({"issues": [issue], "isLast": False, "nextPageToken": "page-2"}),
                   self.response(status=503), self.response(status=200))
        self.settings = make_settings(notification_platforms=frozenset({"mattermost"}))
        self.assertFalse(self.bot.get_recent_mentions(1))
        output = self.output.getvalue()
        self.assertIn("1 issue hasil pencarian Jira (parsial; pencarian belum lengkap).", output)
        self.assertIn("Komentar: 1 diperiksa, 1 dengan mention target", output)
        self.assertIn("Mattermost (Mentions): 1 terkirim, 0 sudah tercache, 0 gagal.", output)
        self.assertNotIn("🏁 Mentions:", output)

    def test_mention_summary_warns_when_embedded_comments_are_incomplete(self):
        issue = self.ticket()
        issue["fields"]["comment"] = {"comments": [self.comment()], "total": 20}
        self.start_patch(patch.object(cache, "load_cache", return_value={
            cache.CACHE_KEY_MENTIONS: ["TEST-1_comment_100_b@example.invalid"],
        }))
        self.serve(self.response({"issues": [issue], "isLast": True}))
        self.assertTrue(self.bot.get_recent_mentions(1))
        output = self.output.getvalue()
        self.assertIn("Komentar: 1 diperiksa, 1 dengan mention target", output)
        self.assertIn("Discord (Mentions): 0 terkirim, 1 sudah tercache, 0 gagal.", output)
        self.assertIn("1 issue memiliki komentar yang belum termuat; "
                      "ringkasan hanya mencakup komentar yang dikembalikan Jira.", output)
        self.request.assert_called_once()

    def test_mention_summary_counts_cache_errors_missing_webhooks_and_sender_exceptions(self):
        issue = self.ticket()
        issue["fields"]["comment"] = {"comments": [self.comment()]}
        self.start_patch(patch.object(cache, "load_cache", side_effect=OSError("fake-secret")))
        self.serve(self.response({"issues": [issue], "isLast": True}))
        self.settings = make_settings(
            notification_platforms=frozenset(PLATFORM_WEBHOOKS),
            webhook_urls={"mattermost": "https://mattermost.example.invalid/hook",
                          "discord": "https://discord.example.invalid/hook", "teams": ""},
        )
        with patch.object(senders, "send_to_mattermost", side_effect=RuntimeError("fake-secret")):
            self.assertTrue(self.bot.get_recent_mentions(1))
        output = self.output.getvalue()
        for destination in ("Mattermost", "Discord", "Teams"):
            self.assertIn(f"{destination} (Mentions): 0 terkirim, 0 sudah tercache, 1 gagal.", output)
        self.assertNotIn("fake-secret", output)
        self.request.assert_called_once()

    def test_mention_summary_counts_exhausted_network_retries_as_one_failed_event(self):
        issue = self.ticket()
        issue["fields"]["comment"] = {"comments": [self.comment()]}
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        self.serve(self.response({"issues": [issue], "isLast": True}),
                   *[requests.exceptions.Timeout("fake-secret") for _ in range(10)])
        self.settings = make_settings(notification_platforms=frozenset({"discord"}))
        self.assertTrue(self.bot.get_recent_mentions(1))
        self.assertIn("Discord (Mentions): 0 terkirim, 0 sudah tercache, 1 gagal.", self.output.getvalue())
        self.assertEqual(self.request.call_count, 11)
        self.assertNotIn("fake-secret", self.output.getvalue())


class CycleTests(OfflineTestCase):
    def test_identity_failure_skips_lookups_and_scans(self):
        with patch.object(jira_api, "check_user_identity", return_value=False), \
                patch.object(jira_api, "resolve_target_users") as lookup, \
                patch.object(scanners, "get_recent_tickets") as tickets:
            self.assertFalse(self.bot.run_poll_cycle())
            lookup.assert_not_called()
            tickets.assert_not_called()
        self.assertEqual(self.runtime.last_success, {})

    def test_lookup_failure_skips_all_scans(self):
        with patch.object(jira_api, "check_user_identity", return_value=True), \
                patch.object(jira_api, "resolve_target_users", return_value=False), \
                patch.object(scanners, "get_recent_tickets") as tickets, \
                patch.object(scanners, "get_recent_assignments") as assignments, \
                patch.object(scanners, "get_recent_mentions") as mentions:
            self.assertFalse(self.bot.run_poll_cycle())
            for scanner in (tickets, assignments, mentions):
                scanner.assert_not_called()

    def test_cycle_recovers_lookup_failure_using_fake_http_only(self):
        self.runtime.user_accounts.clear()
        identity = self.response({"accountId": "bot-id"})
        empty_page = self.response({"issues": [], "isLast": True})
        self.serve(identity, self.response([], status=503), self.response([{"accountId": "id-b"}]),
                   identity, self.response([{"accountId": "id-a"}]), empty_page, empty_page, empty_page)
        self.assertFalse(self.bot.run_poll_cycle())
        self.assertEqual(self.runtime.last_success, {})
        self.assertTrue(self.bot.run_poll_cycle())
        self.assertEqual(set(self.runtime.last_success), {"Tickets", "Assignments", "Mentions"})
        lookup_calls = [request for request in self.request.call_args_list
                        if request.args[1].endswith('/user/search')]
        self.assertEqual([request.kwargs['params']['query'] for request in lookup_calls],
                         ['a@example.invalid', 'b@example.invalid', 'a@example.invalid'])
        search_calls = [request for request in self.request.call_args_list
                        if request.args[1].endswith('/search/jql')]
        self.assertEqual(len(search_calls), 3)
        self.assertTrue(all('-336h' in request.kwargs['params']['jql'] for request in search_calls))

    def test_each_scanner_retains_initial_window_until_fetch_succeeds(self):
        with patch.object(jira_api, "check_user_identity", return_value=True), \
                patch.object(jira_api, "resolve_target_users", return_value=True), \
                patch.object(scanners, "get_recent_tickets", side_effect=[False, True, True]) as tickets, \
                patch.object(scanners, "get_recent_assignments", return_value=True) as assignments, \
                patch.object(scanners, "get_recent_mentions", return_value=True) as mentions:
            for _ in range(3):
                self.bot.run_poll_cycle()
            self.assertEqual([item.args[2] for item in tickets.call_args_list], [336, 336, 1])
            self.assertEqual([item.args[2] for item in assignments.call_args_list], [336, 1, 1])
            self.assertEqual([item.args[2] for item in mentions.call_args_list], [336, 1, 1])

    def test_failed_scanner_does_not_prevent_other_scanners(self):
        with patch.object(jira_api, "check_user_identity", return_value=True), \
                patch.object(jira_api, "resolve_target_users", return_value=True), \
                patch.object(scanners, "get_recent_tickets", side_effect=ValueError("fake-secret")), \
                patch.object(scanners, "get_recent_assignments", return_value=True) as assignments, \
                patch.object(scanners, "get_recent_mentions", return_value=True) as mentions:
            self.bot.run_poll_cycle()
            self.assertNotIn("Tickets", self.runtime.last_success)
            assignments.assert_called_once()
            mentions.assert_called_once()
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_bad_configuration_exits_before_any_polling(self):
        with patch.object(app, "run_poll_cycle") as poll:
            self.assertEqual(app.run(make_env(JIRA_API_TOKEN="")), 1)
            poll.assert_not_called()

    def test_startup_credit_is_printed_once_with_package_version(self):
        """Credit tercetak sekali saat startup dan memakai versi dari paket."""
        with patch.object(app, "load_settings", return_value=self.settings), \
                patch.object(app, "run_poll_cycle", side_effect=KeyboardInterrupt):
            self.assertEqual(app.run(), 0)
        output = self.output.getvalue()
        self.assertEqual(output.count("=========================Credit========================="), 1)
        self.assertIn(f"Version: v{__version__}", output)
        for label, value in app.CREDIT_LINES:
            self.assertIn(f"{label}: {value}", output)

    def test_runner_waits_and_retries_when_cycle_is_skipped(self):
        with patch.object(app, "load_settings", return_value=self.settings), \
                patch.object(app, "run_poll_cycle", side_effect=[False, KeyboardInterrupt]) as poll, \
                patch.object(app.os, "system"):
            self.assertEqual(app.run(), 0)
            self.assertEqual(poll.call_count, 2)
            self.sleep.assert_called_once_with(45)

    def test_invalid_platform_setting_stops_startup_without_polling(self):
        for value in ("", " ", ",", "discord,", "discord,,teams", "slack", "all", "discord,fake-secret"):
            with self.subTest(value=value), patch.object(app, "run_poll_cycle") as poll:
                self.assertEqual(app.run(make_env(NOTIFICATION_PLATFORMS=value)), 1)
                poll.assert_not_called()
        self.assertNotIn("fake-secret", self.output.getvalue())


class DeliveryTests(OfflineTestCase):
    def test_cache_read_failure_does_not_block_other_destination(self):
        self.start_patch(patch.object(cache, "load_cache", side_effect=[OSError("read error"), {}]))
        teams_cache = self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response(status=202))
        self.bot.notify_ticket(self.ticket())
        self.request.assert_called_once()
        self.assertIn("teams.example.invalid", self.request.call_args.args[1])
        teams_cache.assert_called_once_with(cache.CACHE_KEY_TICKETS, "TEST-1", "teams_cache.json")

    def test_invalid_cache_schema_prevents_sending_without_crashing(self):
        for data in ([], {cache.CACHE_KEY_TICKETS: None}, {cache.CACHE_KEY_TICKETS: {}}):
            with self.subTest(data=data), patch.object(cache, "load_cache", return_value=data):
                self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS, "unused-cache.json")
        self.request.assert_not_called()

    def test_sender_timeout_is_handled_and_secret_is_not_logged(self):
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        self.request.side_effect = requests.exceptions.Timeout("https://example.invalid/fake-secret")
        self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS, "unused-cache.json")
        self.bot.send_to_teams("TEST-1", "title", [], "https://jira.example.invalid", cache.CACHE_KEY_TICKETS)
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_successful_delivery_keeps_destination_caches_separate(self):
        temp_parent = str(PREFERRED_TEMP) if PREFERRED_TEMP.is_dir() else None
        real_load, real_save = self.real_load_cache, self.real_save_cache
        with tempfile.TemporaryDirectory(prefix="jirabot-cache-test-", dir=temp_parent) as directory, \
                patch.object(cache, "load_cache", wraps=real_load), \
                patch.object(cache, "save_cache", wraps=real_save):
            self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
            mattermost_cache = str(Path(directory) / "mattermost_cache.json")
            discord_cache = str(Path(directory) / "discord.json")
            teams_cache = str(Path(directory) / "teams.json")
            self.serve(self.response(status=200), self.response(status=204), self.response(status=202))
            self.bot.send_to_mattermost("TEST-1", "message", cache.CACHE_KEY_TICKETS, mattermost_cache)
            self.assertFalse(Path(discord_cache).exists())
            self.assertFalse(Path(teams_cache).exists())
            self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS, discord_cache)
            self.assertFalse(Path(teams_cache).exists())
            self.bot.send_to_teams("TEST-1", "title", [], "https://jira.example.invalid",
                                   cache.CACHE_KEY_TICKETS, teams_cache)
            self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS, discord_cache)
            self.bot.send_to_mattermost("TEST-1", "message", cache.CACHE_KEY_TICKETS, mattermost_cache)
            self.bot.send_to_teams("TEST-1", "title", [], "https://jira.example.invalid",
                                   cache.CACHE_KEY_TICKETS, teams_cache)
            self.assertEqual(self.request.call_count, 3)
            self.assertEqual(real_load(mattermost_cache), {cache.CACHE_KEY_TICKETS: ["TEST-1"]})
            self.assertEqual(real_load(discord_cache), {cache.CACHE_KEY_TICKETS: ["TEST-1"]})
            self.assertEqual(real_load(teams_cache), {cache.CACHE_KEY_TICKETS: ["TEST-1"]})

    def test_rejected_delivery_is_not_cached(self):
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        save = self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response(status=400), self.response(status=503))
        self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS, "unused-cache.json")
        self.bot.send_to_teams("TEST-1", "title", [], "https://jira.example.invalid", cache.CACHE_KEY_TICKETS)
        save.assert_not_called()

    def test_disabled_destination_does_not_read_cache_or_send(self):
        for disabled in PLATFORM_WEBHOOKS:
            enabled = frozenset(PLATFORM_WEBHOOKS) - {disabled}
            with self.subTest(disabled=disabled):
                self.settings = make_settings(notification_platforms=enabled)
                self.send_for_test(disabled)
        self.request.assert_not_called()
        self.cache_load.assert_not_called()
        self.cache_save.assert_not_called()

    def test_absent_platform_setting_defaults_to_all_and_routes_all_events(self):
        self.settings = load_settings(make_env(NOTIFICATION_PLATFORMS=None))
        with patch.object(senders, "send_to_mattermost") as mattermost, \
                patch.object(senders, "send_to_discord") as discord, \
                patch.object(senders, "send_to_teams") as teams:
            self.notify_all_event_types()
            for sender in (mattermost, discord, teams):
                self.assertEqual(sender.call_count, 3)

    def test_all_platform_combinations_route_each_event_only_to_selected_senders(self):
        for size in range(1, 4):
            for selected in combinations(PLATFORM_WEBHOOKS, size):
                with self.subTest(selected=selected), \
                        patch.object(senders, "send_to_mattermost") as mattermost, \
                        patch.object(senders, "send_to_discord") as discord, \
                        patch.object(senders, "send_to_teams") as teams:
                    self.settings = load_settings(make_env(NOTIFICATION_PLATFORMS=",".join(selected)))
                    self.sleep.reset_mock()
                    self.notify_all_event_types()
                    senders_map = {"mattermost": mattermost, "discord": discord, "teams": teams}
                    for name, sender in senders_map.items():
                        self.assertEqual(sender.call_count, 3 if name in selected else 0)
                    self.assertEqual(self.sleep.call_count, 3 * len(selected))
        self.request.assert_not_called()
        self.cache_load.assert_not_called()

    def test_all_platforms_use_old_event_ids_messages_and_fixed_cache_paths(self):
        self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
        with patch.object(senders, "send_to_mattermost") as mattermost, \
                patch.object(senders, "send_to_discord") as discord, \
                patch.object(senders, "send_to_teams") as teams:
            history = self.notify_all_event_types()
            expected_ids = ["TEST-1", f"TEST-1_assigned_@b_{history['created']}",
                            "TEST-1_comment_100_b@example.invalid"]
            categories = [cache.CACHE_KEY_TICKETS, cache.CACHE_KEY_ASSIGNMENTS, cache.CACHE_KEY_MENTIONS]
            for index, request in enumerate(mattermost.call_args_list):
                self.assertEqual(request.args[1], expected_ids[index])
                self.assertEqual(request.args[3:], (categories[index], "mattermost_cache.json"))
                self.assertEqual(discord.call_args_list[index].args[1], expected_ids[index])
                self.assertEqual(teams.call_args_list[index].args[1], expected_ids[index])
                self.assertEqual(discord.call_args_list[index].args[3:], (categories[index], "discord_cache.json"))
                self.assertEqual(teams.call_args_list[index].args[5:], (categories[index], "teams_cache.json"))
                self.assertNotIn("<@", request.args[2])
            self.assertIn("created by @a", mattermost.call_args_list[0].args[2])
            self.assertIn("@b assigned to", mattermost.call_args_list[1].args[2])
            self.assertIn('@b was mentioned by **Author**', mattermost.call_args_list[2].args[2])
            self.assertIn('> "@BPlease check"', mattermost.call_args_list[2].args[2])

    def test_default_cache_paths_stay_separate_even_if_none_is_passed(self):
        load = self.start_patch(patch.object(cache, "load_cache", return_value={}))
        save = self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response(status=200), self.response(status=200), self.response(status=200))
        self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
        for platform in PLATFORM_WEBHOOKS:
            self.send_for_test(platform)
        expected_paths = ["mattermost_cache.json", "discord_cache.json", "teams_cache.json"]
        self.assertEqual(load.call_args_list, [call(path) for path in expected_paths])
        self.assertEqual(save.call_args_list,
                         [call(cache.CACHE_KEY_TICKETS, "TEST-1", path) for path in expected_paths])

    def test_senders_resolve_omitted_paths_from_shared_mapping(self):
        mapped_paths = {platform: f"isolated/{platform}_cache.json" for platform in PLATFORM_WEBHOOKS}
        load = self.start_patch(patch.object(cache, "load_cache", return_value={}))
        save = self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(self.response(status=200), self.response(status=200), self.response(status=200))
        self.settings = make_settings(
            notification_platforms=frozenset(PLATFORM_WEBHOOKS), cache_files=mapped_paths
        )
        self.bot.send_to_mattermost("TEST-1", "message", cache.CACHE_KEY_TICKETS)
        self.bot.send_to_discord("TEST-1", "message", cache.CACHE_KEY_TICKETS)
        self.bot.send_to_teams("TEST-1", "title", [], "https://jira.example.invalid", cache.CACHE_KEY_TICKETS)
        self.assertEqual(load.call_args_list, [call(path) for path in mapped_paths.values()])
        self.assertEqual(save.call_args_list,
                         [call(cache.CACHE_KEY_TICKETS, "TEST-1", path) for path in mapped_paths.values()])

    def test_generic_cache_helpers_require_an_explicit_path(self):
        with self.assertRaises(TypeError):
            self.real_load_cache()
        with self.assertRaises(TypeError):
            self.real_save_cache({})
        with self.assertRaises(TypeError):
            cache.is_ticket_notified(cache.CACHE_KEY_TICKETS, "TEST-1")
        with self.assertRaises(TypeError):
            cache.add_to_cache(cache.CACHE_KEY_TICKETS, "TEST-1")
        self.cache_load.assert_not_called()
        self.cache_save.assert_not_called()

    def test_each_sender_only_caches_its_accepted_statuses(self):
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        save = self.start_patch(patch.object(cache, "add_to_cache"))
        accepted = {"mattermost": {200}, "discord": {200, 204}, "teams": {200, 202}}
        self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
        for platform in PLATFORM_WEBHOOKS:
            for status in (200, 202, 204, 400, 429, 503):
                with self.subTest(platform=platform, status=status):
                    save.reset_mock()
                    self.serve(self.response(status=status))
                    result = self.send_for_test(platform)
                    self.assertEqual(result, "sent" if status in accepted[platform] else "failed")
                    self.assertEqual(save.call_count, int(status in accepted[platform]))

    def test_legacy_cached_events_are_not_resent_on_any_platform(self):
        temp_parent = str(PREFERRED_TEMP) if PREFERRED_TEMP.is_dir() else None
        legacy_events = {
            cache.CACHE_KEY_TICKETS: ["TEST-1"],
            cache.CACHE_KEY_ASSIGNMENTS: ["TEST-1_assigned_@b_2026-10-27T01:02:03.123+0000"],
            cache.CACHE_KEY_MENTIONS: ["TEST-1_comment_100_b@example.invalid"],
        }
        real_load, real_save = self.real_load_cache, self.real_save_cache
        with tempfile.TemporaryDirectory(prefix="jirabot-legacy-cache-", dir=temp_parent) as directory, \
                patch.object(cache, "load_cache", wraps=real_load):
            self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
            for platform in PLATFORM_WEBHOOKS:
                path = str(Path(directory) / f"{platform}_cache.json")
                real_save(legacy_events, path)
                for category, event_ids in legacy_events.items():
                    self.send_for_test(platform, path, event_ids[0], category)
                self.assertEqual(real_load(path), legacy_events)
        self.request.assert_not_called()
        self.cache_save.assert_not_called()

    def test_unexpected_sender_failure_does_not_block_other_platforms_or_event_types(self):
        self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
        for failing in PLATFORM_WEBHOOKS:
            with self.subTest(failing=failing), \
                    patch.object(senders, "send_to_mattermost") as mattermost, \
                    patch.object(senders, "send_to_discord") as discord, \
                    patch.object(senders, "send_to_teams") as teams:
                senders_map = {"mattermost": mattermost, "discord": discord, "teams": teams}
                senders_map[failing].side_effect = RuntimeError("fake-secret")
                self.notify_all_event_types()
                for sender in senders_map.values():
                    self.assertEqual(sender.call_count, 3)
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_mattermost_timeout_does_not_block_discord_or_teams(self):
        self.start_patch(patch.object(cache, "load_cache", return_value={}))
        save = self.start_patch(patch.object(cache, "add_to_cache"))
        self.serve(*[requests.exceptions.Timeout("fake-secret") for _ in range(10)],
                   self.response(status=204), self.response(status=202))
        self.settings = make_settings(notification_platforms=frozenset(PLATFORM_WEBHOOKS))
        self.bot.notify_ticket(self.ticket())
        self.assertEqual(self.request.call_count, 12)
        self.assertEqual(save.call_args_list, [
            call(cache.CACHE_KEY_TICKETS, "TEST-1", "discord_cache.json"),
            call(cache.CACHE_KEY_TICKETS, "TEST-1", "teams_cache.json"),
        ])
        self.assertNotIn("fake-secret", self.output.getvalue())

    def test_delivery_isolation_does_not_swallow_keyboard_interrupt(self):
        sender = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.bot.deliver_notification("discord", sender)


if __name__ == "__main__":
    unittest.main()
