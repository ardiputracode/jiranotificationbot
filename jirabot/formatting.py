"""
Tujuan: Membangun seluruh teks dan payload notifikasi untuk tiga platform.
Tanggung jawab: Menyediakan helper mention, payload message Teams untuk
Power Automate, pemotongan komentar, serta template pesan tiket/assignment/
mention yang identik dengan versi lama. Semua builder bersifat murni agar
mudah diuji dengan golden string.
"""

import html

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


def teams_text(value):
    """Escape teks agar aman di HTML pesan Teams; newline jadi <br>."""
    return html.escape(str(value), quote=False).replace("\n", "<br>")


def teams_link(url, label):
    """Buat tautan HTML aman untuk dikaitkan ke Jira."""
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(str(label), quote=False)}</a>'


def build_teams_mention_payload(email, prefix, message_html):
    """
    Payload untuk flow Power Automate:
    pesan di Teams = prefix + [mention email] + message.
    email boleh kosong (flow harus punya Condition untuk kasus ini).
    """
    return {
        "email": email if is_valid_email(email) else "",
        "prefix": prefix,
        "message": message_html,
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
