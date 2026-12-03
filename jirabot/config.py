"""
Tujuan: Memuat dan memvalidasi seluruh konfigurasi bot dari environment/.env.
Tanggung jawab: Menghasilkan Settings immutable berisi kredensial Jira, daftar
pengguna, platform aktif, webhook, path cache, dan timezone tampilan.
Efek samping: Membaca environment (dan .env bila env tidak diberikan) serta
mencetak daftar platform aktif saat validasi berhasil.
"""

import os
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

# Urutan dict menentukan urutan pengiriman dan pesan log platform.
PLATFORM_WEBHOOKS = {
    "mattermost": "MATTERMOST_WEBHOOK_URL",
    "discord": "DISCORD_WEBHOOK_URL",
    "teams": "TEAMS_WEBHOOK_URL",
}
PLATFORM_CACHE_FILES = {
    "mattermost": "mattermost_cache.json",
    "discord": "discord_cache.json",
    "teams": "teams_cache.json",
}
DEFAULT_REQUEST_TIMEOUT = (5, 15)  # connect timeout, read timeout (detik)


@dataclass(frozen=True)
class Settings:
    """Konfigurasi statis yang dibangun sekali saat startup."""

    jira_domain: str
    jira_email: str
    jira_api_token: str
    user_emails: tuple[str, ...]
    projects: tuple[str, ...]
    discord_ids_map: Mapping[str, str]
    notification_platforms: frozenset[str]
    display_timezone: ZoneInfo
    cache_files: Mapping[str, str]
    webhook_urls: Mapping[str, str]
    debug: bool


def is_valid_email(value):
    """True jika nilai berbentuk email sederhana tanpa spasi/koma."""
    return isinstance(value, str) and re.fullmatch(r"[^\s@,]+@[^\s@,]+", value) is not None


def validate_http_url(value, name):
    """Validasi tanpa memasukkan URL (yang dapat berisi secret) ke error."""
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in ("http", "https") and parsed.hostname
            and not parsed.username and not parsed.password
            and not parsed.fragment and not any(char.isspace() for char in value)
        )
        parsed.port  # Memvalidasi port juga.
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{name} harus berupa URL HTTP/HTTPS valid tanpa kredensial atau fragment.")
    return parsed


def configured_user_emails(value):
    """Pecah daftar email sambil mempertahankan ejaan untuk kompatibilitas cache."""
    return tuple(dict.fromkeys(email.strip() for email in value.split(",") if email.strip()))


def parse_notification_platforms(value):
    """Variabel tidak ada berarti semua platform; kosong bukan default."""
    if value is None:
        return frozenset(PLATFORM_WEBHOOKS)
    platforms = [item.strip().lower() for item in value.split(",")]
    if not platforms or any(platform not in PLATFORM_WEBHOOKS for platform in platforms):
        raise ValueError("NOTIFICATION_PLATFORMS harus berisi mattermost, discord, dan/atau teams, dipisahkan koma; tidak boleh kosong.")
    return frozenset(platforms)


def platform_enabled(settings, platform):
    """True hanya jika platform dipilih pada konfigurasi startup."""
    return platform in settings.notification_platforms


def _env_text(env, name, default=""):
    value = env.get(name, default)
    return value.strip() if isinstance(value, str) else default


def _parse_discord_mapping(value):
    """Ubah JIRA_TO_DISCORD_IDS menjadi mapping @username -> ID numerik."""
    mapping = {}
    if not value:
        return mapping
    for item in value.split(","):
        username, separator, discord_id = item.strip().partition(":")
        username, discord_id = username.strip(), discord_id.strip()
        if (not separator or not re.fullmatch(r"@[^\s@:,]+", username)
                or not re.fullmatch(r"[0-9]+", discord_id)
                or int(discord_id) <= 0 or username in mapping):
            raise ValueError("JIRA_TO_DISCORD_IDS harus berformat @username:ID_numerik, tanpa username duplikat.")
        mapping[username] = discord_id
    return mapping


def load_settings(env=None):
    """Bangun Settings dari environment; angkat ValueError dengan pesan aman.

    Args:
        env: Mapping environment eksplisit untuk pengujian. Jika None, .env
            dimuat lebih dulu lalu os.environ digunakan.

    Returns:
        Settings immutable yang sudah tervalidasi.
    """
    if env is None:
        load_dotenv()
        env = os.environ

    platforms = parse_notification_platforms(env.get("NOTIFICATION_PLATFORMS"))
    domain = _env_text(env, "JIRA_DOMAIN").rstrip("/")
    email = _env_text(env, "JIRA_EMAIL")
    token = _env_text(env, "JIRA_API_TOKEN")
    if not all((domain, email, token)):
        raise ValueError("JIRA_DOMAIN, JIRA_EMAIL, dan JIRA_API_TOKEN wajib diisi.")
    parsed = validate_http_url(domain, "JIRA_DOMAIN")
    if parsed.query:
        raise ValueError("JIRA_DOMAIN tidak boleh memiliki query string.")
    if not is_valid_email(email):
        raise ValueError("JIRA_EMAIL tidak valid.")

    user_emails = configured_user_emails(_env_text(env, "JIRA_USERS"))
    if not user_emails or not all(is_valid_email(item) for item in user_emails):
        raise ValueError("JIRA_USERS wajib berisi daftar email valid, dipisahkan koma.")

    mapping = {}
    if "discord" in platforms:
        mapping = _parse_discord_mapping(_env_text(env, "JIRA_TO_DISCORD_IDS"))

    webhook_urls = {}
    for platform, name in PLATFORM_WEBHOOKS.items():
        if platform not in platforms:
            continue
        value = _env_text(env, name)
        if not value:
            raise ValueError(f"{name} wajib diisi karena {platform} dipilih di NOTIFICATION_PLATFORMS.")
        validate_http_url(value, name)
        webhook_urls[platform] = value

    cache_files = dict(PLATFORM_CACHE_FILES)
    try:
        active_cache_paths = [os.path.normcase(os.path.realpath(cache_files[platform])) for platform in platforms]
    except (OSError, ValueError):
        raise ValueError("Path cache platform aktif tidak valid.") from None
    if len(set(active_cache_paths)) != len(active_cache_paths):
        raise ValueError("Setiap platform aktif wajib menggunakan file cache berbeda.")

    try:
        display_timezone = ZoneInfo("Asia/Jakarta")
    except ZoneInfoNotFoundError:
        raise ValueError("Timezone Asia/Jakarta tidak tersedia. Instal paket tzdata.") from None

    settings = Settings(
        jira_domain=domain,
        jira_email=email,
        jira_api_token=token,
        user_emails=user_emails,
        # JIRA_PROJECTS dipertahankan untuk kompatibilitas .env lama; belum dipakai.
        projects=tuple(item.strip() for item in _env_text(env, "JIRA_PROJECTS").split(",") if item.strip()),
        discord_ids_map=MappingProxyType(mapping),
        notification_platforms=platforms,
        display_timezone=display_timezone,
        cache_files=MappingProxyType(cache_files),
        webhook_urls=MappingProxyType(webhook_urls),
        debug=_env_text(env, "DEBUG").lower() == "true",
    )
    print(f"📣 Platform notifikasi aktif: {', '.join(name for name in PLATFORM_WEBHOOKS if name in platforms)}")
    return settings
