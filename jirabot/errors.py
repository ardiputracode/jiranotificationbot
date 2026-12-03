"""
Tujuan: Menyediakan tipe error dan guard validasi data Jira.
Tanggung jawab: Mendefinisikan InvalidDataError, require_* untuk memvalidasi
struktur payload, serta daftar error yang boleh diisolasi per record.
Catatan: Exception jaringan (requests) sengaja tidak termasuk agar dapat
ditangani terpisah oleh pemanggil yang mengetahui konteks HTTP.
"""

# Error data yang berasal dari payload Jira; pesannya aman ditampilkan.
RECORD_ERRORS = (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError)


class InvalidDataError(ValueError):
    """Pesan validasi terkontrol yang aman ditampilkan tanpa payload/secret."""


def require_mapping(value, name):
    if not isinstance(value, dict):
        raise InvalidDataError(f"{name} harus berupa object.")
    return value


def require_list(value, name):
    if not isinstance(value, list):
        raise InvalidDataError(f"{name} harus berupa list.")
    return value


def require_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise InvalidDataError(f"{name} harus berupa teks yang tidak kosong.")
    return value
