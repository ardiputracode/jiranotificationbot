"""
Tujuan: Menyediakan helper logging sederhana untuk bot.
Tanggung jawab: Mencetak pesan debug saat DEBUG aktif dan mencatat record Jira
yang dilewati tanpa membocorkan payload ataupun secret.
Efek samping: Menulis ke stdout.
"""

from .errors import InvalidDataError


def log_record_error(context, error):
    """Catat record yang dilewati; exception HTTP tidak boleh membocorkan URL."""
    reason = str(error) if isinstance(error, InvalidDataError) else type(error).__name__
    print(f"⚠️ {context}: record dilewati ({reason}).")


def debug_print(debug, message):
    """Cetak pesan hanya ketika mode debug diaktifkan pada konfigurasi."""
    if debug:
        print(message)
