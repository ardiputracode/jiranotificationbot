"""
Tujuan: Menjalankan scanner tiket baru, assignment, dan mention dari Jira.
Tanggung jawab: Menyusun event dari data Jira, membangun pesan via formatting,
mengirim lewat senders, serta menghitung statistik scan mention.
Efek samping: Memanggil Jira API, mengirim notifikasi, dan mencetak ringkasan.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone

from . import cache, senders
from .config import PLATFORM_WEBHOOKS, is_valid_email, platform_enabled
from .errors import RECORD_ERRORS, require_list, require_mapping, require_text
from .formatting import (
    assignment_message,
    comment_snippet,
    display_comment,
    email_to_discord_mention,
    email_to_username,
    mention_message_discord,
    mention_message_mattermost,
    teams_link,
    teams_text,
    ticket_message,
)
from .jira_api import (
    escape_jql_string,
    extract_mention_ids_from_adf,
    extract_text_from_adf,
    fetch_issues,
    format_wib,
    issue_details,
    parse_jira_timestamp,
    process_issues,
    target_accounts,
)
from .logging_utils import log_record_error


def notify_ticket(settings, runtime, issue):
    """Kirim notifikasi tiket baru ke seluruh platform aktif."""
    key, fields, summary = issue_details(issue)
    reporter = require_mapping(fields.get('reporter') or {}, "reporter")
    reporter_email = reporter.get('emailAddress')
    if not is_valid_email(reporter_email):
        reporter_email = next((email for email, account_id in target_accounts(settings, runtime).items()
                               if account_id == reporter.get('accountId')), None)
    reporter_label = reporter.get('displayName') or 'Unknown reporter'
    if not isinstance(reporter_label, str):
        reporter_label = 'Unknown reporter'
    reporter_name = email_to_username(reporter_email) if reporter_email else reporter_label
    reporter_mention = (email_to_discord_mention(reporter_email, settings.discord_ids_map)
                        if reporter_email else reporter_label)
    created_wib = format_wib(settings.display_timezone, parse_jira_timestamp(fields.get('created')))
    key_url = f"{settings.jira_domain}/browse/{key}"

    senders.deliver_notification(
        settings, "mattermost", senders.send_to_mattermost, settings, key,
        ticket_message(reporter_name, key_url, summary, created_wib),
        cache.CACHE_KEY_TICKETS, settings.cache_files["mattermost"],
    )
    senders.deliver_notification(
        settings, "discord", senders.send_to_discord, settings, key,
        ticket_message(reporter_mention, key_url, summary, created_wib),
        cache.CACHE_KEY_TICKETS, settings.cache_files["discord"],
    )
    senders.deliver_notification(
        settings, "teams", senders.send_to_teams, settings, key,
        reporter_email or "",
        "🆕 New ticket created by" + ("" if reporter_email else f" {teams_text(reporter_label)}"),
        (
            f"<br>- {teams_link(key_url, key)} - {teams_text(summary)}"
            f"<br>- {teams_text(created_wib)}"
        ),
        cache.CACHE_KEY_TICKETS, settings.cache_files["teams"],
    )


def get_recent_tickets(settings, runtime, hours=336):
    """Cari tiket reporter target; error satu issue tidak menghentikan scan."""
    accounts = target_accounts(settings, runtime)
    if not accounts:
        print("⚠️ Mapping accountId belum lengkap — skip Tickets.")
        return False
    user_ids_clause = ", ".join(escape_jql_string(account_id) for account_id in accounts.values())
    jql_query = f'reporter IN ({user_ids_clause}) AND created >= "-{hours}h" ORDER BY created ASC'
    issues, complete = fetch_issues(settings, jql_query, 'summary,created,reporter', 'Tickets')
    process_issues(issues, lambda issue: notify_ticket(settings, runtime, issue))
    return complete


def _latest_assignment(histories, emails_by_id, key):
    """Pilih satu perubahan assignee terakhir yang cocok dengan target user."""
    for history in reversed(histories):
        try:
            history = require_mapping(history, "history")
            items = require_list(history.get('items'), "history items")
            assigned_at = parse_jira_timestamp(history.get('created'))
        except RECORD_ERRORS as error:
            log_record_error(f"{key} history", error)
            continue
        for item in items:
            try:
                item = require_mapping(item, "history item")
                if item.get('field') != 'assignee':
                    continue
                account_id = item.get('to')
                if account_id is not None and not isinstance(account_id, str):
                    raise ValueError("accountId assignee tidak valid.")
                matched_email = emails_by_id.get(account_id)
                if matched_email:
                    return matched_email, history['created'], assigned_at
            except RECORD_ERRORS as error:
                log_record_error(f"{key} history item", error)
    return None


def notify_assignment(settings, runtime, issue, cutoff_time, accounts):
    """Kirim notifikasi assignment terbaru yang masih dalam jendela waktu."""
    key, fields, summary = issue_details(issue)
    emails_by_id = {account_id: email for email, account_id in accounts.items()}
    changelog = require_mapping(issue.get('changelog', {}), "changelog")
    histories = require_list(changelog.get('histories', []), "histories")
    matched = _latest_assignment(histories, emails_by_id, key)
    if matched is None:
        return
    matched_assignee_email, assigned_at_raw, assigned_at = matched
    if assigned_at < cutoff_time:
        return

    key_url = f"{settings.jira_domain}/browse/{key}"
    unique_cache_id = f"{key}_assigned_{email_to_username(matched_assignee_email)}_{assigned_at_raw}"
    assigned_time_str = format_wib(settings.display_timezone, assigned_at)
    assignee_name = email_to_username(matched_assignee_email)
    assignee_mention = email_to_discord_mention(matched_assignee_email, settings.discord_ids_map)

    senders.deliver_notification(
        settings, "mattermost", senders.send_to_mattermost, settings, unique_cache_id,
        assignment_message(assignee_name, key_url, summary, assigned_time_str),
        cache.CACHE_KEY_ASSIGNMENTS, settings.cache_files["mattermost"],
    )
    senders.deliver_notification(
        settings, "discord", senders.send_to_discord, settings, unique_cache_id,
        assignment_message(assignee_mention, key_url, summary, assigned_time_str),
        cache.CACHE_KEY_ASSIGNMENTS, settings.cache_files["discord"],
    )
    senders.deliver_notification(
        settings, "teams", senders.send_to_teams, settings, unique_cache_id,
        matched_assignee_email, "📌",
        (
            f" assigned to<br>- {teams_link(key_url, key)} - {teams_text(summary)}"
            f"<br>- Assigned at: {teams_text(assigned_time_str)}"
        ),
        cache.CACHE_KEY_ASSIGNMENTS, settings.cache_files["teams"],
    )


def get_recent_assignments(settings, runtime, hours=336):
    """Cari assignment baru untuk target user dalam jendela waktu."""
    accounts = target_accounts(settings, runtime)
    if not accounts:
        print("⚠️ Mapping accountId belum lengkap — skip Assignments.")
        return False
    conditions = [f'assignee CHANGED TO {escape_jql_string(account_id)} AFTER "-{hours}h"'
                  for account_id in accounts.values()]
    jql_query = f"({' OR '.join(conditions)}) ORDER BY updated ASC"
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=hours)
    issues, complete = fetch_issues(settings, jql_query, 'summary,assignee', 'Assignments', expand='changelog')
    process_issues(issues, lambda issue: notify_assignment(settings, runtime, issue, cutoff_time, accounts))
    return complete


def notify_comment(settings, runtime, comment, key, summary, cutoff_time, accounts, stats=None):
    """Kirim notifikasi mention pada satu komentar ke penerima yang cocok."""
    comment = require_mapping(comment, "comment")
    comment_id = require_text(comment.get('id'), "comment id")
    dt_created = parse_jira_timestamp(comment.get('created'))
    updated = comment.get('updated')
    dt_comment = parse_jira_timestamp(updated) if updated is not None else dt_created
    if dt_comment < cutoff_time:
        if stats is not None:
            stats["comments"]["outside_window"] += 1
        return
    edited = dt_comment > dt_created
    author = require_mapping(
        (comment.get('updateAuthor') if edited else None) or comment.get('author') or {},
        "comment author",
    )
    author_name = author.get('displayName') or 'Someone'
    if not isinstance(author_name, str):
        raise ValueError("displayName author harus berupa teks.")
    body_dict = require_mapping(comment.get('body'), "comment body")
    comment_text_full = extract_text_from_adf(body_dict).strip()
    mention_ids = extract_mention_ids_from_adf(body_dict)
    mentioned_emails = [email for email, account_id in accounts.items() if account_id in mention_ids]
    if not mentioned_emails:
        if stats is not None:
            stats["comments"]["without_mentions"] += 1
        return

    display_text = display_comment(comment_text_full)
    key_url = f"{settings.jira_domain}/browse/{key}?focusedCommentId={comment_id}"
    commented_time_str = format_wib(settings.display_timezone, dt_comment)
    time_label = "Updated at" if edited else "Commented at"
    delivery_stats = stats["deliveries"] if stats is not None else None
    if stats is not None:
        stats["comments"]["matched"] += 1
        stats["events"] += len(mentioned_emails)

    for mentioned_email in mentioned_emails:
        # Pertahankan ID lama: edit hanya mengirim ke penerima yang belum dicache.
        unique_cache_id = f"{key}_comment_{comment_id}_{mentioned_email}"
        username = email_to_username(mentioned_email)
        mention = email_to_discord_mention(mentioned_email, settings.discord_ids_map)

        senders.deliver_notification(
            settings, "mattermost", senders.send_to_mattermost, settings, unique_cache_id,
            mention_message_mattermost(username, author_name, key_url, summary,
                                       time_label, commented_time_str, display_text),
            cache.CACHE_KEY_MENTIONS, settings.cache_files["mattermost"],
            delivery_stats=delivery_stats,
        )
        senders.deliver_notification(
            settings, "discord", senders.send_to_discord, settings, unique_cache_id,
            mention_message_discord(mention, author_name, key_url, summary,
                                    time_label, commented_time_str, display_text),
            cache.CACHE_KEY_MENTIONS, settings.cache_files["discord"],
            delivery_stats=delivery_stats,
        )
        senders.deliver_notification(
            settings, "teams", senders.send_to_teams, settings, unique_cache_id,
            mentioned_email, "💬",
            (
                f" was mentioned by <b>{teams_text(author_name)}</b>"
                f"<br>- {teams_link(key_url, key)} - {teams_text(summary)}"
                f"<br>- {time_label}: {teams_text(commented_time_str)}"
                f"<br><i>{teams_text(display_text)}</i>"
            ),
            cache.CACHE_KEY_MENTIONS, settings.cache_files["teams"],
            delivery_stats=delivery_stats,
        )


def notify_mentions(settings, runtime, issue, cutoff_time, accounts, stats=None):
    """Periksa seluruh komentar pada issue dan kirim mention yang relevan."""
    key, fields, summary = issue_details(issue)
    comment_data = require_mapping(fields.get('comment', {}), "comment data")
    comments = require_list(comment_data.get('comments', []), "comments")
    total = comment_data.get('total')
    if stats is not None and isinstance(total, int) and total > len(comments):
        stats["incomplete_comment_issues"] += 1
    for comment in comments:
        if stats is not None:
            stats["comments"]["checked"] += 1
        comment_id = comment.get('id', 'Unknown comment') if isinstance(comment, dict) else 'Unknown comment'
        try:
            notify_comment(settings, runtime, comment, key, summary, cutoff_time, accounts, stats)
        except RECORD_ERRORS as error:
            if stats is not None:
                stats["comments"]["invalid"] += 1
            log_record_error(f"{key} comment {comment_id}", error)


def print_mention_summary(stats):
    """Cetak ringkasan scan mention per kategori dan platform aktif."""
    comments = stats["comments"]
    print(
        f"📊 Mentions — Komentar: {comments['checked']} diperiksa, "
        f"{comments['matched']} dengan mention target, "
        f"{comments['outside_window']} di luar rentang waktu, "
        f"{comments['without_mentions']} tanpa mention target, {comments['invalid']} tidak valid."
    )
    print(f"📊 Mentions — Pasangan komentar–penerima: {stats['events']}.")
    for platform, counts in stats["deliveries"].items():
        destination = {"mattermost": "Mattermost", "discord": "Discord", "teams": "Teams"}[platform]
        print(
            f"📊 {destination} (Mentions): {counts['sent']} terkirim, "
            f"{counts['cached']} sudah tercache, {counts['failed']} gagal."
        )
    if stats["invalid_issues"]:
        print(f"⚠️ Mentions: {stats['invalid_issues']} issue tidak valid; komentarnya tidak dapat diperiksa.")
    if stats["incomplete_comment_issues"]:
        print(
            f"⚠️ Mentions: {stats['incomplete_comment_issues']} issue memiliki komentar yang belum termuat; "
            "ringkasan hanya mencakup komentar yang dikembalikan Jira."
        )


def get_recent_mentions(settings, runtime, hours=336):
    """Cari mention target pada komentar yang dibuat atau diedit dalam jendela."""
    accounts = target_accounts(settings, runtime)
    if not accounts:
        print("⚠️ Mapping accountId belum lengkap — skip Mentions.")
        return False
    conditions = [f'comment ~ {escape_jql_string(account_id)}' for account_id in accounts.values()]
    jql_query = f'({" OR ".join(conditions)}) AND updated >= "-{hours}h" ORDER BY updated ASC'
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=hours)
    issues, complete = fetch_issues(settings, jql_query, 'summary,comment', 'Mentions')
    if not complete:
        print(f"⚠️ Mentions: {len(issues)} issue hasil pencarian Jira (parsial; pencarian belum lengkap).")
    stats = {
        "comments": Counter(),
        "events": 0,
        "deliveries": {platform: Counter() for platform in PLATFORM_WEBHOOKS if platform_enabled(settings, platform)},
        "incomplete_comment_issues": 0,
    }
    stats["invalid_issues"] = process_issues(
        issues, lambda issue: notify_mentions(settings, runtime, issue, cutoff_time, accounts, stats)
    )
    print_mention_summary(stats)
    return complete
