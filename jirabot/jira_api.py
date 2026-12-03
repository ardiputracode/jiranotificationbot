"""
Tujuan: Menjadi klien Jira REST API v3 untuk autentikasi, lookup pengguna,
pencarian issue, dan parsing data Jira/ADF.
Tanggung jawab: Menyediakan safe_request dengan retry jaringan/rate limit,
validasi respons, konversi waktu WIB, serta helper pemrosesan record.
Efek samping: Melakukan request HTTP ke Jira, membaca sleep/retry, dan mencetak log.
"""

import time
from datetime import datetime

import requests
from requests.auth import HTTPBasicAuth

from .config import DEFAULT_REQUEST_TIMEOUT
from .errors import (
    RECORD_ERRORS,
    InvalidDataError,
    require_list,
    require_mapping,
    require_text,
)
from .logging_utils import log_record_error


def _retry_after_seconds(response):
    """Ambil Retry-After dalam detik; abaikan nilai yang tidak valid."""
    headers = getattr(response, "headers", None)
    raw_value = headers.get("Retry-After") if hasattr(headers, "get") else None
    if isinstance(raw_value, str) and raw_value.strip().isdigit():
        return int(raw_value.strip())
    return None


def safe_request(method, url, max_retries=10, delay=10, **kwargs):
    """
    Lakukan request HTTP dengan retry untuk timeout/koneksi dan rate limit.

    HTTP 429 hanya diulang bila header Retry-After berisi detik yang valid;
    respons lain dikembalikan apa adanya agar pemanggil menentukan statusnya.
    """
    if max_retries < 1:
        raise ValueError("max_retries minimal 1.")
    if kwargs.get("timeout") is None:
        kwargs["timeout"] = DEFAULT_REQUEST_TIMEOUT
    for attempt in range(1, max_retries + 1):
        try:
            response = requests.request(method, url, **kwargs)
        except requests.exceptions.Timeout:
            print(f"⏱️ [TIMEOUT] Request {method} gagal (Percobaan {attempt}/{max_retries}).")
            if attempt == max_retries:
                raise
            time.sleep(delay)
            continue
        except requests.exceptions.ConnectionError:
            print(f"🔌 [KONEKSI TERPUTUS] Request {method} gagal (Percobaan {attempt}/{max_retries}).")
            if attempt == max_retries:
                raise
            time.sleep(delay)
            continue

        retry_after = _retry_after_seconds(response)
        if response.status_code == 429 and retry_after is not None and attempt < max_retries:
            wait_seconds = max(0, min(retry_after, 60))
            print(f"⏳ [RATE LIMIT] Request {method} dibatasi; menunggu {wait_seconds} dtk "
                  f"(Percobaan {attempt}/{max_retries}).")
            time.sleep(wait_seconds)
            continue
        return response


def read_json_response(response, expected_type):
    """Parse JSON respons dan pastikan tipe atasnya sesuai; pesan error aman."""
    try:
        data = response.json()
    except ValueError:
        raise ValueError("Respons Jira bukan JSON valid.") from None
    if not isinstance(data, expected_type):
        raise ValueError("Struktur respons Jira tidak sesuai.")
    return data


def parse_jira_timestamp(value):
    """Terima ISO dengan/tanpa pecahan detik; tolak waktu tanpa timezone."""
    value = require_text(value, "timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise InvalidDataError("Format timestamp Jira tidak valid.") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvalidDataError("Timestamp Jira tidak memiliki timezone.")
    return parsed


def format_wib(display_timezone, dt):
    """Format waktu ke zona tampilan; timezone wajib sudah diinisialisasi."""
    if display_timezone is None:
        raise ValueError("Timezone belum diinisialisasi oleh validasi startup.")
    return dt.astimezone(display_timezone).strftime('%d %b %Y, %H:%M WIB')


def check_user_identity(settings):
    """True hanya jika autentikasi dan struktur respons identitas valid."""
    if not all([settings.jira_domain, settings.jira_email, settings.jira_api_token]):
        print("🔐 Identitas Jira gagal: kredensial belum lengkap.")
        return False
    url = f"{settings.jira_domain.rstrip('/')}/rest/api/3/myself"
    try:
        response = safe_request(
            "GET", url, headers={"Accept": "application/json"},
            auth=HTTPBasicAuth(settings.jira_email, settings.jira_api_token), timeout=10,
        )
        if response.status_code != 200:
            print(f"🔐 Identitas Jira gagal (HTTP {response.status_code}).")
            return False
        user_data = read_json_response(response, dict)
        require_text(user_data.get("accountId"), "accountId")
        if user_data.get("active") is False:
            print("🔐 Akun Jira tidak aktif.")
            return False
        print(f"🔐 Identitas Jira OK: {user_data.get('displayName') or 'Unknown user'}")
        return True
    except requests.exceptions.RequestException as error:
        print(f"🔐 Pemeriksaan identitas Jira gagal ({type(error).__name__}); akan dicoba kembali.")
    except ValueError as error:
        print(f"🔐 Identitas Jira gagal: {error}")
    return False


def get_account_id_from_email(settings, email):
    """Pilih exact email match, atau satu hasil unik jika email disembunyikan."""
    url = f"{settings.jira_domain.rstrip('/')}/rest/api/3/user/search"
    try:
        response = safe_request(
            "GET", url, headers={"Accept": "application/json"}, params={"query": email},
            auth=HTTPBasicAuth(settings.jira_email, settings.jira_api_token), timeout=5,
        )
        if response.status_code != 200:
            print(f"⚠️ Lookup {email} gagal (HTTP {response.status_code}).")
            return None
        users = read_json_response(response, list)
        candidates = {}
        exact_matches = {}
        for user in users:
            user = require_mapping(user, "user")
            account_id = require_text(user.get("accountId"), "accountId")
            if user.get("active") is False:
                continue
            returned_email = user.get("emailAddress")
            if returned_email is not None and not isinstance(returned_email, str):
                raise ValueError("emailAddress pada respons user tidak valid.")
            if returned_email and returned_email.casefold() == email.casefold():
                exact_matches[account_id] = user
            if not returned_email:
                candidates[account_id] = user
        if len(exact_matches) == 1:
            return next(iter(exact_matches))
        # Jangan pilih hasil pertama dari respons yang ambigu atau terpotong.
        if not exact_matches and len(users) == 1 and len(candidates) == 1:
            return next(iter(candidates))
        print(f"⚠️ Lookup {email}: pengguna tidak ditemukan atau hasil ambigu.")
    except requests.exceptions.RequestException as error:
        print(f"⚠️ Lookup {email} gagal ({type(error).__name__}).")
    except ValueError as error:
        print(f"⚠️ Lookup {email} gagal: {error}")
    return None


def resolve_target_users(settings, runtime):
    """Cache lookup sukses; ulangi hanya yang gagal, tanpa menggeser email/ID."""
    for email in settings.user_emails:
        if not runtime.user_accounts.get(email):
            account_id = get_account_id_from_email(settings, email)
            if account_id:
                runtime.user_accounts[email] = account_id
    pairs = {email: runtime.user_accounts.get(email) for email in settings.user_emails}
    if not pairs or not all(isinstance(account_id, str) and account_id.strip() for account_id in pairs.values()):
        print("⚠️ Lookup belum lengkap; polling ditunda dan akan dicoba kembali.")
        return False
    if len(set(pairs.values())) != len(pairs):
        print("⚠️ Beberapa email mengarah ke accountId yang sama; polling ditunda.")
        # Ulangi lookup pada siklus selanjutnya, jangan mengunci hasil ambigu.
        runtime.user_accounts.clear()
        return False
    return True


def target_accounts(settings, runtime):
    """Kembalikan hanya mapping lengkap; jangan pernah membentuk filter kosong."""
    pairs = {email: runtime.user_accounts.get(email) for email in settings.user_emails}
    if not pairs or not all(isinstance(value, str) and value.strip() for value in pairs.values()):
        return {}
    if len(set(pairs.values())) != len(pairs):
        return {}
    return pairs


def extract_text_from_adf(node):
    """Ekstrak teks murni dari Atlassian Document Format (Jira API v3)."""
    node = require_mapping(node, "node ADF")

    text = ""
    node_type = node.get("type")

    if node_type == "text":
        value = node.get("text", "")
        if not isinstance(value, str):
            raise InvalidDataError("text ADF harus berupa teks.")
        text += value
    elif node_type == "mention":
        # Ambil nama asli dari mention jika ada, atau fallback ke '@mention'
        attrs = require_mapping(node.get("attrs", {}), "attrs ADF")
        value = attrs.get("text") or "@mention"
        if not isinstance(value, str):
            raise InvalidDataError("text mention harus berupa teks.")
        text += value

    if "content" in node:
        for child in require_list(node["content"], "content ADF"):
            text += extract_text_from_adf(child)

    # Tambahkan baris baru setelah paragraf agar format terbaca rapi
    if node_type == "paragraph":
        text += "\n"

    return text


def extract_mention_ids_from_adf(node):
    """Ambil accountId unik hanya dari node mention, bukan teks/metadata ADF."""
    node = require_mapping(node, "node ADF")
    account_ids = set()
    if node.get("type") == "mention":
        attrs = require_mapping(node.get("attrs", {}), "attrs ADF")
        account_ids.add(require_text(attrs.get("id"), "accountId mention"))
    if "content" in node:
        for child in require_list(node["content"], "content ADF"):
            account_ids.update(extract_mention_ids_from_adf(child))
    return account_ids


def escape_jql_string(value):
    """Bungkus nilai sebagai literal JQL yang aman dari quote/backslash."""
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


def fetch_issues(settings, jql_query, fields, label, expand=None):
    """Validasi setiap halaman; hasil parsial tidak dianggap scan selesai."""
    print(f"🔎 JQL ({label}):\n{jql_query}\n")
    all_issues = []
    next_page_token = None
    seen_tokens = set()
    try:
        while True:
            query = {'jql': jql_query, 'maxResults': 100, 'fields': fields}
            if expand:
                query['expand'] = expand
            if next_page_token:
                query['nextPageToken'] = next_page_token
            response = safe_request(
                "GET", f"{settings.jira_domain.rstrip('/')}/rest/api/3/search/jql",
                headers={"Accept": "application/json"}, params=query,
                auth=HTTPBasicAuth(settings.jira_email, settings.jira_api_token),
            )
            if response.status_code != 200:
                print(f"⚠️ Jira {label} gagal (HTTP {response.status_code}); hasil belum lengkap.")
                return all_issues, False
            data = read_json_response(response, dict)
            issues = require_list(data.get('issues'), "issues")
            is_last = data.get('isLast', True)
            if not isinstance(is_last, bool):
                raise ValueError("isLast harus berupa boolean.")
            all_issues.extend(issues)
            if settings.debug:
                print(f"🛠️ {label}: menerima {len(issues)} issue.")
            if is_last:
                print(f"🏁 {label}: {len(all_issues)} issue hasil pencarian Jira.")
                return all_issues, True
            next_page_token = require_text(data.get('nextPageToken'), "nextPageToken")
            if next_page_token in seen_tokens:
                raise ValueError("Token pagination Jira berulang.")
            seen_tokens.add(next_page_token)
            time.sleep(0.5)
    except requests.exceptions.RequestException as error:
        print(f"⚠️ Jira {label} gagal ({type(error).__name__}); akan dicoba kembali.")
    except ValueError as error:
        print(f"⚠️ Jira {label}: {error}")
    return all_issues, False


def issue_details(issue):
    """Validasi struktur issue dan kembalikan key, fields, serta summary siap pakai."""
    issue = require_mapping(issue, "issue")
    key = require_text(issue.get('key'), "issue key")
    fields = require_mapping(issue.get('fields'), "fields")
    summary = fields.get('summary')
    if summary is None:
        summary = 'No summary'
    if not isinstance(summary, str):
        raise InvalidDataError("summary harus berupa teks.")
    return key, fields, summary


def process_issues(issues, handler):
    """Jalankan handler per issue tanpa membiarkan satu record menghentikan scan."""
    invalid_count = 0
    for issue in issues:
        key = issue.get('key', 'Unknown issue') if isinstance(issue, dict) else 'Unknown issue'
        try:
            handler(issue)
        except RECORD_ERRORS as error:
            invalid_count += 1
            log_record_error(str(key), error)
    return invalid_count
