"""
Tujuan: Mengelola cache JSON deduplikasi notifikasi per platform.
Tanggung jawab: Membaca/menulis cache secara atomic, memotong entri lama,
mengecek event yang sudah terkirim, dan mencatat status cache sebelum kirim.
Efek samping: Membuat atau memperbarui file cache di path yang diberikan.
"""

import json
import os

from .errors import RECORD_ERRORS, require_list, require_mapping

MAX_ENTRIES_PER_CACHE = 2000  # batas entri per key
CACHE_KEY_TICKETS = "new_ticket_notification"
CACHE_KEY_ASSIGNMENTS = "assignee_changed_notification"
CACHE_KEY_MENTIONS = "mention_notification"


def load_cache(cache_file) -> dict:
    """Baca path cache eksplisit; jika tidak ada atau JSON rusak, kembalikan dict kosong."""
    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as file:
                return json.load(file)
        except json.JSONDecodeError:
            # Cegah crash jika file ada tapi isinya corrupt / kosong
            print(f"⚠️ [WARNING] File {cache_file} korup. Memulai cache baru.")
            return {}
    return {}


def save_cache(cache: dict, cache_file) -> None:
    """Tulis dict ke file JSON secara atomic. Potong jika melebihi MAX_ENTRIES."""
    for key, values in list(cache.items()):
        if isinstance(values, list) and len(values) > MAX_ENTRIES_PER_CACHE:
            # Ambil item terbaru dari belakang
            cache[key] = values[-MAX_ENTRIES_PER_CACHE:]

    # Atomic write: tulis ke file sementara dulu untuk mencegah korup
    temp_file = f"{cache_file}.tmp"
    try:
        with open(temp_file, "w", encoding="utf-8") as file:
            json.dump(cache, file, indent=4, ensure_ascii=False)

        # Timpa file lama dengan file baru secara instan dan aman
        os.replace(temp_file, cache_file)
    except Exception as error:
        print(f"❌ [ERROR] Gagal menyimpan cache: {error}")


def is_ticket_notified(cache_key, key, cache_file) -> bool:
    """True jika event sudah tercatat pada kategori cache platform tersebut."""
    cache = require_mapping(load_cache(cache_file), "cache")
    return key in require_list(cache.get(cache_key, []), "cache category")


def add_to_cache(cache_key, key, cache_file) -> None:
    """Catat event baru ke cache setelah pengiriman berhasil."""
    try:
        cache = load_cache(cache_file)
        key_list = cache.setdefault(cache_key, [])

        if key not in key_list:
            key_list.append(key)
            save_cache(cache, cache_file)
    except Exception as error:
        print(f"⚠️ Gagal menyimpan '{key}' ke cache ({cache_file}): {error}")


def notification_cache_status(cache_key, id_cache, cache_file, destination):
    """Bedakan cache hit dan error baca; keduanya tetap mencegah pengiriman."""
    try:
        if is_ticket_notified(cache_key, id_cache, cache_file):
            print(f"⏭️ '{id_cache}' sudah dinotifikasi ke {destination} — skip.")
            return "cached"
    except RECORD_ERRORS as error:
        print(f"⚠️ Cache {destination} tidak dapat dibaca ({type(error).__name__}); pengiriman ditunda.")
        return "failed"
    return "pending"
