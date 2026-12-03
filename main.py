"""
Tujuan: Menjadi entrypoint aplikasi Jira notification bot.
Tanggung jawab: Mendelegasikan seluruh alur ke jirabot.app.run; konfigurasi
dimuat dari .env oleh lapisan config saat startup.
Alur: python main.py -> validasi konfigurasi -> polling Jira -> notifikasi.
"""

import sys

from jirabot.app import run


def _configure_console():
    """Paksa stdout/stderr UTF-8 agar emoji log tidak gagal di console Windows lama."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    _configure_console()
    raise SystemExit(run())
