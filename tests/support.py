"""
Tujuan: Menyediakan fixture dan adapter bersama untuk seluruh tes offline.
Tanggung jawab: Membangun Settings/Runtime palsu, environment valid, serta
facade yang memanggil modul jirabot dengan settings/runtime milik tes.
Catatan: Tidak membaca .env dan tidak melakukan HTTP nyata.
"""

from datetime import timedelta, timezone

from jirabot import app, cache, jira_api, scanners, senders
from jirabot.config import (
    PLATFORM_CACHE_FILES,
    PLATFORM_WEBHOOKS,
    Settings,
)
from jirabot.errors import RECORD_ERRORS, InvalidDataError

BASE_ENV = {
    "JIRA_DOMAIN": "https://jira.example.invalid",
    "JIRA_EMAIL": "bot@example.invalid",
    "JIRA_API_TOKEN": "fake-token",
    "JIRA_USERS": "a@example.invalid,b@example.invalid",
    "NOTIFICATION_PLATFORMS": "discord,teams",
    "MATTERMOST_WEBHOOK_URL": "https://mattermost.example.invalid/webhook/fake-secret",
    "DISCORD_WEBHOOK_URL": "https://discord.example.invalid/webhook/fake-secret",
    "TEAMS_WEBHOOK_URL": "https://teams.example.invalid/webhook/fake-secret",
    "JIRA_TO_DISCORD_IDS": "@a:123,@b:456",
}


def make_env(**overrides):
    """Salin environment dasar lalu terapkan override; nilai None menghapus key."""
    env = dict(BASE_ENV)
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def make_settings(**overrides):
    """Bangun Settings palsu tanpa membaca environment."""
    values = {
        "jira_domain": "https://jira.example.invalid",
        "jira_email": "bot@example.invalid",
        "jira_api_token": "fake-token",
        "user_emails": ("a@example.invalid", "b@example.invalid"),
        "projects": (),
        "discord_ids_map": {"@a": "123", "@b": "456"},
        "notification_platforms": frozenset({"discord", "teams"}),
        "display_timezone": timezone(timedelta(hours=7)),
        "cache_files": dict(PLATFORM_CACHE_FILES),
        "webhook_urls": {
            "mattermost": "https://mattermost.example.invalid/webhook/fake-secret",
            "discord": "https://discord.example.invalid/webhook/fake-secret",
            "teams": "https://teams.example.invalid/webhook/fake-secret",
        },
        "debug": False,
    }
    values.update(overrides)
    return Settings(**values)


class BotHarness:
    """Facade tipis agar tes dapat memanggil fungsi modul tanpa mengulang argumen."""

    CACHE_KEY_TICKETS = cache.CACHE_KEY_TICKETS
    CACHE_KEY_ASSIGNMENTS = cache.CACHE_KEY_ASSIGNMENTS
    CACHE_KEY_MENTIONS = cache.CACHE_KEY_MENTIONS
    PLATFORM_WEBHOOKS = PLATFORM_WEBHOOKS
    PLATFORM_CACHE_FILES = PLATFORM_CACHE_FILES
    RECORD_ERRORS = RECORD_ERRORS
    InvalidDataError = InvalidDataError

    def __init__(self, case):
        self.case = case

    @property
    def settings(self):
        return self.case.settings

    @property
    def runtime(self):
        return self.case.runtime

    def safe_request(self, *args, **kwargs):
        return jira_api.safe_request(*args, **kwargs)

    def check_user_identity(self):
        return jira_api.check_user_identity(self.settings)

    def get_account_id_from_email(self, email):
        return jira_api.get_account_id_from_email(self.settings, email)

    def resolve_target_users(self):
        return jira_api.resolve_target_users(self.settings, self.runtime)

    def target_accounts(self):
        return jira_api.target_accounts(self.settings, self.runtime)

    def fetch_issues(self, jql_query, fields, label, expand=None):
        return jira_api.fetch_issues(self.settings, jql_query, fields, label, expand)

    def parse_jira_timestamp(self, value):
        return jira_api.parse_jira_timestamp(value)

    def format_wib(self, value):
        return jira_api.format_wib(self.settings.display_timezone, value)

    def process_issues(self, issues, handler):
        return jira_api.process_issues(issues, handler)

    def notify_ticket(self, issue):
        return scanners.notify_ticket(self.settings, self.runtime, issue)

    def get_recent_tickets(self, hours=336):
        return scanners.get_recent_tickets(self.settings, self.runtime, hours)

    def notify_assignment(self, issue, cutoff_time, accounts):
        return scanners.notify_assignment(self.settings, self.runtime, issue, cutoff_time, accounts)

    def get_recent_assignments(self, hours=336):
        return scanners.get_recent_assignments(self.settings, self.runtime, hours)

    def notify_comment(self, comment, key, summary, cutoff_time, accounts):
        return scanners.notify_comment(self.settings, self.runtime, comment, key, summary, cutoff_time, accounts)

    def notify_mentions(self, issue, cutoff_time, accounts):
        return scanners.notify_mentions(self.settings, self.runtime, issue, cutoff_time, accounts)

    def get_recent_mentions(self, hours=336):
        return scanners.get_recent_mentions(self.settings, self.runtime, hours)

    def print_mention_summary(self, stats):
        return scanners.print_mention_summary(stats)

    def send_to_mattermost(self, id_cache, message, cache_key, cache_file=None):
        return senders.send_to_mattermost(self.settings, id_cache, message, cache_key, cache_file)

    def send_to_discord(self, id_cache, message, cache_key, cache_file=None):
        return senders.send_to_discord(self.settings, id_cache, message, cache_key, cache_file)

    def send_to_teams(self, id_cache, email, prefix, message_html, cache_key, cache_file=None):
        return senders.send_to_teams(self.settings, id_cache, email, prefix, message_html, cache_key, cache_file)

    def deliver_notification(self, platform, sender, *args, delivery_stats=None, **kwargs):
        return senders.deliver_notification(
            self.settings, platform, sender, *args, delivery_stats=delivery_stats, **kwargs
        )

    def run_poll_cycle(self):
        return app.run_poll_cycle(self.settings, self.runtime)
