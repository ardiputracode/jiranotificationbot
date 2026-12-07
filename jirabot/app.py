"""
Tujuan: Menjalankan siklus polling Jira dan loop utama bot.
Tanggung jawab: Memvalidasi startup, mencetak atribusi aplikasi sekali, memeriksa
identitas/mapping pengguna, menentukan jendela waktu per scanner berdasarkan scan
sukses terakhir, dan menjalankan scanner secara berurutan tanpa saling menghentikan.
Efek samping: Melakukan request Jira, mengirim notifikasi, sleep, dan clear layar.
"""

import math
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

from . import __version__, jira_api, scanners
from .config import load_settings
from .errors import RECORD_ERRORS

POLL_INTERVAL_SECONDS = 45
STARTUP_DELAY_SECONDS = 5
MAX_WINDOW_HOURS = 336
TICKET_SCAN = "Tickets"
ASSIGNMENT_SCAN = "Assignments"
MENTION_SCAN = "Mentions"

# Atribusi aplikasi; versi diambil dari sumber tunggal di jirabot/__init__.py.
CREDIT_LINES = (
    ("Version", f"v{__version__}"),
    ("Developer", "Ardi Putra"),
    ("AI assistance", "Coding fully assisted by AI"),
    ("GitHub", "@ardiputracode"),
    ("Source Code", "jiranotificationbot - github.com/ardiputracode/jiranotificationbot"),
    ("License", "Internal Use Only"),
)


def print_startup_credit():
    """Cetak blok atribusi aplikasi sekali sebelum loop polling dimulai."""
    print("\n=========================Credit=========================")
    for label, value in CREDIT_LINES:
        print(f"{label}: {value}")


@dataclass
class Runtime:
    """State yang berubah selama bot berjalan."""

    user_accounts: dict = field(default_factory=dict)
    # Waktu mulai scan sukses terakhir per scanner; None berarti belum pernah sukses.
    last_success: dict = field(default_factory=dict)


def window_hours(runtime, scanner_name, now=None):
    """Hitung jendela query dari scan sukses terakhir, minimal 1 dan maksimal 336 jam."""
    last_success = runtime.last_success.get(scanner_name)
    if last_success is None:
        return MAX_WINDOW_HOURS
    now = now or datetime.now(timezone.utc)
    elapsed_seconds = max(0.0, (now - last_success).total_seconds())
    return min(MAX_WINDOW_HOURS, max(1, math.floor(elapsed_seconds / 3600) + 1))


def _scanners():
    """Resolusi scanner saat runtime agar mudah diganti pada pengujian."""
    return (
        (TICKET_SCAN, scanners.get_recent_tickets),
        (ASSIGNMENT_SCAN, scanners.get_recent_assignments),
        (MENTION_SCAN, scanners.get_recent_mentions),
    )


def run_poll_cycle(settings, runtime):
    """Jalankan satu siklus; False hanya jika identitas atau mapping belum siap."""
    if not jira_api.check_user_identity(settings) or not jira_api.resolve_target_users(settings, runtime):
        return False
    time.sleep(STARTUP_DELAY_SECONDS)
    scan_errors = RECORD_ERRORS + (requests.exceptions.RequestException,)
    for name, scanner in _scanners():
        hours = window_hours(runtime, name)
        scan_started_at = datetime.now(timezone.utc)
        try:
            if scanner(settings, runtime, hours):
                runtime.last_success[name] = scan_started_at
        except scan_errors as error:
            print(f"⚠️ Scanner {name} gagal ({type(error).__name__}); scanner lain tetap dilanjutkan.")
    return True


def run(env=None):
    """Validasi konfigurasi lalu jalankan loop polling sampai Ctrl+C."""
    print_startup_credit()
    try:
        settings = load_settings(env)
    except ValueError as error:
        print(f"❌ Konfigurasi tidak valid: {error}")
        return 1

    runtime = Runtime()
    loop = 1
    try:
        while True:
            print(f"\n=========================Loop ke-{loop}=========================")
            run_poll_cycle(settings, runtime)
            print(f"\nLoop ke-{loop} selesai, menunggu selanjutnya")
            loop += 1
            time.sleep(POLL_INTERVAL_SECONDS)
            os.system('cls' if os.name == 'nt' else 'clear')
    except KeyboardInterrupt:
        print("\nProgram dihentikan.")
    return 0
