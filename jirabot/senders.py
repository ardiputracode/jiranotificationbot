"""
Tujuan: Mengirim notifikasi ke Mattermost, Discord, dan Microsoft Teams.
Tanggung jawab: Menyusun payload per platform, memeriksa cache sebelum kirim,
mencatat event setelah sukses, dan mengisolasi kegagalan antar tujuan.
Efek samping: Melakukan HTTP POST ke webhook, membaca/menulis cache, dan sleep
satu detik setelah setiap percobaan pengiriman.
"""

import time

import requests

from . import cache
from .config import platform_enabled
from .formatting import build_teams_mention_payload
from .jira_api import safe_request
from .logging_utils import debug_print


def send_to_mattermost(settings, id_cache, pesan_notifikasi_mattermost, cache_key, cache_file=None):
    """
    Kirim pesan teks ke Mattermost tanpa mengirim event yang sudah tercache.

    Returns:
        str: "sent", "cached", "failed", atau "disabled".
    """
    if not platform_enabled(settings, "mattermost"):
        return "disabled"
    debug_print(settings.debug, "🔍 DEBUG: send_to_mattermost dipanggil")
    debug_print(settings.debug, f" key = {id_cache}")
    debug_print(settings.debug, f" Pesan{pesan_notifikasi_mattermost}")
    debug_print(settings.debug, "🔍 END-DEBUG: send_to_mattermost")

    if not cache_file:
        cache_file = settings.cache_files["mattermost"]
    webhook_url = settings.webhook_urls.get("mattermost", "")
    if not webhook_url:
        print("⚠️ MATTERMOST_WEBHOOK_URL belum dikonfigurasi di .env — skip kirim.")
        return "failed"
    cache_status = cache.notification_cache_status(cache_key, id_cache, cache_file, "Mattermost")
    if cache_status != "pending":
        return cache_status

    payload = {
        "username": "Audio QA - Jira Bot",
        "icon_url": "https://i.ibb.co.com/8nwCfvdY/avatar.png",
        "text": pesan_notifikasi_mattermost,
    }

    try:
        response = safe_request(
            "POST",
            webhook_url,
            max_retries=10,
            delay=10,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        if response.status_code == 200:
            # Simpan ke cache HANYA jika pengiriman berhasil
            cache.add_to_cache(cache_key, id_cache, cache_file)
            print("-" * 50)
            print(pesan_notifikasi_mattermost)
            print(f"✅ Notifikasi '{id_cache}' dikirim ke Mattermost & dicache.")
            print("-" * 50)
            return "sent"
        print(f"⚠️ Gagal kirim ke Mattermost (Status {response.status_code})")
    except requests.exceptions.RequestException as error:
        print(f"❌ Error saat mengirim ke Mattermost ({type(error).__name__}).")
    return "failed"


def send_to_discord(settings, id_cache, pesan_notifikasi_discord, cache_key, cache_file=None):
    """
    Kirim pesan teks ke Discord tanpa mengirim event yang sudah tercache.

    Returns:
        str: "sent", "cached", "failed", atau "disabled".
    """
    if not platform_enabled(settings, "discord"):
        return "disabled"
    debug_print(settings.debug, "🔍 DEBUG: send_to_discord dipanggil")
    debug_print(settings.debug, f" key = {id_cache}")
    debug_print(settings.debug, f" Pesan:\n{pesan_notifikasi_discord}")
    debug_print(settings.debug, "🔍 END-DEBUG: send_to_discord")

    if not cache_file:
        cache_file = settings.cache_files["discord"]
    webhook_url = settings.webhook_urls.get("discord", "")
    if not webhook_url:
        print("⚠️ DISCORD_WEBHOOK_URL belum dikonfigurasi di .env — skip kirim.")
        return "failed"
    cache_status = cache.notification_cache_status(cache_key, id_cache, cache_file, "Discord")
    if cache_status != "pending":
        return cache_status

    payload = {
        "username": "Audio QA - Jira Bot",
        "avatar_url": "https://i.ibb.co.com/8nwCfvdY/avatar.png",
        "content": pesan_notifikasi_discord,
    }

    try:
        response = safe_request(
            "POST",
            webhook_url,
            max_retries=10,
            delay=10,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        # Webhook Discord merespons 204 (No Content) saat sukses.
        if response.status_code in [200, 204]:
            cache.add_to_cache(cache_key, id_cache, cache_file)
            print("-" * 50)
            print(pesan_notifikasi_discord)
            print(f"✅ Notifikasi '{id_cache}' dikirim ke Discord & dicache.")
            print("-" * 50)
            return "sent"
        print(f"⚠️ Gagal kirim ke Discord (Status {response.status_code})")
    except requests.exceptions.RequestException as error:
        print(f"❌ Error saat mengirim ke Discord ({type(error).__name__}).")
    return "failed"


def send_to_teams(settings, id_cache, email, prefix, message_html, cache_key, cache_file=None):
    """
    Kirim payload message ke Microsoft Teams melalui webhook Power Automate
    tanpa mengirim event yang sudah tercache.

    Payload berisi {email, prefix, message} yang dirakit flow Power Automate
    menjadi pesan di Teams dengan @mention.

    Returns:
        str: "sent", "cached", "failed", atau "disabled".
    """
    if not platform_enabled(settings, "teams"):
        return "disabled"
    if not cache_file:
        cache_file = settings.cache_files["teams"]
    debug_print(settings.debug, "🔍 DEBUG: send_to_teams dipanggil")
    debug_print(settings.debug, f" key = {id_cache}")
    debug_print(settings.debug, "🔍 END-DEBUG: send_to_teams")

    webhook_url = settings.webhook_urls.get("teams", "")
    if not webhook_url:
        print("⚠️ TEAMS_WEBHOOK_URL belum dikonfigurasi di .env — skip kirim.")
        return "failed"
    cache_status = cache.notification_cache_status(cache_key, id_cache, cache_file, "Teams")
    if cache_status != "pending":
        return cache_status

    payload = build_teams_mention_payload(email, prefix, message_html)
    try:
        response = safe_request(
            "POST",
            webhook_url,
            max_retries=10,
            delay=10,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        # Teams webhook biasanya merespons 200 OK atau 202 Accepted.
        if response.status_code in [200, 202]:
            cache.add_to_cache(cache_key, id_cache, cache_file)
            print("-" * 50)
            print(f"✅ Notifikasi '{id_cache}' dikirim ke Teams & dicache.")
            print("-" * 50)
            return "sent"
        print(f"⚠️ Gagal kirim ke Teams (Status {response.status_code})")
    except requests.exceptions.RequestException as error:
        print(f"❌ Error saat mengirim ke Teams ({type(error).__name__}).")
    return "failed"


def deliver_notification(settings, platform, sender, *args, delivery_stats=None, **kwargs):
    """Isolasi kegagalan per tujuan; platform nonaktif tidak memanggil sender."""
    if not platform_enabled(settings, platform):
        return "disabled"
    try:
        outcome = sender(*args, **kwargs)
    except Exception as error:
        # Batas isolasi integrasi: error satu sender tidak membatalkan sender lain.
        # Jangan sertakan exception message yang dapat memuat URL webhook.
        print(f"⚠️ Pengiriman ke {platform} gagal ({type(error).__name__}); tujuan lain tetap dilanjutkan.")
        outcome = "failed"
    if outcome not in ("sent", "cached", "failed"):
        outcome = "failed"
    if delivery_stats is not None:
        delivery_stats[platform][outcome] += 1
    time.sleep(1)
    return outcome
