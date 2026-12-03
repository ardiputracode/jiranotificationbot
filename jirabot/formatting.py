"""
Tujuan: Membangun seluruh teks dan payload notifikasi untuk tiga platform.
Tanggung jawab: Menyediakan helper mention, Adaptive Card Teams, pemotongan
komentar, serta template pesan tiket/assignment/mention yang identik dengan
versi lama. Semua builder bersifat murni agar mudah diuji dengan golden string.
"""

from .config import is_valid_email

COMMENT_DISPLAY_LIMIT = 1600
COMMENT_SNIPPET_LIMIT = 200


def email_to_username(email):
    """Ubah email menjadi username Mattermost dengan awalan '@'."""
    if not is_valid_email(email):
        return "Unknown user"
    return "@" + email.split("@")[0]


def email_to_discord_mention(email, discord_ids_map):
    """Ubah email menjadi mention Discord bila mapping tersedia."""
    username = email_to_username(email)
    if username in discord_ids_map:
        return f"<@{discord_ids_map[username]}>"
    return username


def build_teams_adaptive_card(title, facts, url_link):
    """Bangun payload Adaptive Card untuk Microsoft Teams."""
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "type": "AdaptiveCard",
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "version": "1.4",
                    "body": [
                        {
                            "type": "TextBlock",
                            "size": "Medium",
                            "weight": "Bolder",
                            "text": title,
                            "color": "Attention",
                        },
                        {
                            "type": "FactSet",
                            "facts": facts,
                        },
                    ],
                    "actions": [
                        {
                            "type": "Action.OpenUrl",
                            "title": "View in Jira",
                            "url": url_link,
                        }
                    ],
                },
            }
        ],
    }


def display_comment(text):
    """Potong komentar hanya bila melebihi batas, lalu tambahkan penanda."""
    if len(text) > COMMENT_DISPLAY_LIMIT:
        return text[:COMMENT_DISPLAY_LIMIT] + " ... (More details in Jira)"
    return text


def comment_snippet(display_text):
    """Buat cuplikan satu baris untuk FactSet Teams."""
    snippet = display_text[:COMMENT_SNIPPET_LIMIT].replace('\n', ' ')
    if len(display_text) > COMMENT_SNIPPET_LIMIT:
        snippet += "..."
    return snippet


def escape_discord(text):
    """Escape karakter penanda format Discord yang dipakai template."""
    return text.replace('*', '\\*').replace('_', '\\_')


def format_blockquote(text):
    """Beri awalan quote Mattermost pada setiap baris komentar."""
    return text.replace('\n', '\n> ')


def ticket_message(reporter, key_url, summary, created_wib):
    """Template pesan tiket baru; dipakai Mattermost dan Discord."""
    return (
        f":new: New ticket created by {reporter}\n"
        f"- {key_url} - {summary}\n"
        f"- {created_wib}"
    )


def assignment_message(assignee, key_url, summary, assigned_time_str):
    """Template pesan assignment; spasi setelah \"to\" dipertahankan seperti versi lama."""
    return (
        f":pushpin: {assignee} assigned to \n"
        f"- {key_url} - {summary}\n"
        f"- Assigned at: {assigned_time_str}"
    )


def mention_message_mattermost(username, author, key_url, summary, time_label,
                               commented_time_str, display_text):
    """Template mention Mattermost dengan komentar sebagai blockquote."""
    return (
        f":speech_balloon: {username} was mentioned by **{author}**\n"
        f"- {key_url} - {summary}\n"
        f"- {time_label}: {commented_time_str}\n"
        f"> \"{format_blockquote(display_text)}\""
    )


def mention_message_discord(mention, author, key_url, summary, time_label,
                            commented_time_str, display_text):
    """Template mention Discord dengan teks komentar yang sudah di-escape."""
    return (
        f":speech_balloon: {mention} was mentioned by **{author}**\n"
        f"- {key_url} - {summary}\n"
        f"- {time_label}: {commented_time_str}\n"
        f"_*{escape_discord(display_text)}*_"
    )


def ticket_facts(key, summary, reporter, created_wib):
    """Susun FactSet Teams untuk event tiket baru."""
    return [
        {"title": "Key:", "value": key},
        {"title": "Summary:", "value": summary},
        {"title": "Reporter:", "value": reporter},
        {"title": "Created:", "value": created_wib},
    ]


def assignment_facts(key, summary, assignee, assigned_time_str):
    """Susun FactSet Teams untuk event assignment."""
    return [
        {"title": "Key:", "value": key},
        {"title": "Summary:", "value": summary},
        {"title": "Assignee:", "value": assignee},
        {"title": "Assigned:", "value": assigned_time_str},
    ]


def mention_facts(key, summary, mentioned, author, snippet, time_label, commented_time_str):
    """Susun FactSet Teams untuk event mention beserta label waktu yang sesuai."""
    return [
        {"title": "Key:", "value": key},
        {"title": "Summary:", "value": summary},
        {"title": "Mentioned:", "value": mentioned},
        {"title": "Author:", "value": author},
        {"title": "Comment:", "value": snippet},
        {"title": time_label, "value": commented_time_str},
    ]
