# Jira notification bot

Bot polling Jira yang mengirim notifikasi tiket baru, assignment, dan mention ke Mattermost, Discord, dan/atau Microsoft Teams.

![tests](https://github.com/ardiputracode/jiranotificationbot/actions/workflows/tests.yml/badge.svg)

## Struktur

```text
main.py              entrypoint (python main.py)
jirabot/
  config.py          Settings immutable + validasi .env
  cache.py           cache dedup per platform (format lama, kompatibel)
  jira_api.py        HTTP, auth, lookup user, pencarian, ADF
  formatting.py      teks pesan + payload Teams (Power Automate)
  senders.py         pengiriman per platform dan isolasi error
  scanners.py        scanner tiket/assignment/mention
  app.py             siklus polling + loop utama
tests/               tes offline (mock HTTP, tanpa .env)
```

## Setup

1. Buat virtual environment, lalu install dependensi:

   ```console
   python -m pip install -r requirements.txt
   ```

2. Salin `.env.example` menjadi `.env`, isi kredensial Jira dan URL webhook. Jangan commit `.env`.
3. Jalankan `python main.py` atau `jira bot.bat`.

## Konfigurasi

| Variabel | Wajib | Keterangan |
| --- | --- | --- |
| `JIRA_DOMAIN` | ya | URL Jira Cloud, mis. `https://domain.atlassian.net` |
| `JIRA_EMAIL` | ya | Email akun bot |
| `JIRA_API_TOKEN` | ya | API token Atlassian |
| `JIRA_USERS` | ya | Email pengguna yang dipantau, dipisahkan koma |
| `NOTIFICATION_PLATFORMS` | tidak | `mattermost,discord,teams`; jika baris tidak ada, semua aktif |
| `MATTERMOST_WEBHOOK_URL` | jika aktif | Webhook Mattermost |
| `DISCORD_WEBHOOK_URL` | jika aktif | Webhook Discord |
| `TEAMS_WEBHOOK_URL` | jika aktif | Webhook Teams |
| `JIRA_TO_DISCORD_IDS` | tidak | `@username:ID` untuk mention Discord |
| `DEBUG` | tidak | `true` untuk log debug |

`NOTIFICATION_PLATFORMS` kosong, berisi nama tak dikenal, atau elemen kosong (`discord,`) akan menolak startup. Platform nonaktif tidak mengirim pesan atau menyentuh cache.

## Cache dan kompatibilitas

Cache tetap memakai file dan format lama:

| Platform | File | Kategori |
| --- | --- | --- |
| Mattermost | `mattermost_cache.json` | `new_ticket_notification`, `assignee_changed_notification`, `mention_notification` |
| Discord | `discord_cache.json` | sama |
| Teams | `teams_cache.json` | sama |

- Format event ID tidak berubah: `KEY`, `KEY_assigned_@user_<timestamp>`, `KEY_comment_<commentId>_<email>`.
- Cache lama dapat langsung dipakai tanpa migrasi. Jangan hapus atau menimpa cache yang sudah berisi riwayat.
- File cache adalah state runtime dan di-`.gitignore` secara default. Cadangkan sebelum menjalankan versi baru.
- Cache ditulis atomic (`.tmp` + `os.replace`) dan dipotong pada 2.000 entri per kategori.

## Perilaku notifikasi

- Tiket baru: reporter target, ditampilkan dengan waktu WIB.
- Assignment: perubahan assignee terakhir yang cocok untuk target user.
- Mention: dicocokkan dari `attrs.id` node ADF `mention`, bukan dari teks biasa. Komentar hasil edit memakai waktu `updated` dan `updateAuthor` bila tersedia.
- Kegagalan satu platform tidak membatalkan platform lain. Webhook yang gagal tidak dicache sehingga dicoba lagi pada siklus berikutnya.
- Jendela scan dihitung dari scan sukses terakhir (maksimum 336 jam), sehingga outage panjang tidak melewatkan event.

## Pengujian

```console
python -B -m unittest discover -s tests -v
```

Tes berjalan offline: tidak memuat `.env`, tidak menghubungi layanan asli, dan tidak memakai cache produksi. GitHub Actions menjalankan suite yang sama pada setiap push dan pull request (Ubuntu/Windows, Python 3.13/3.14).

Agar tes wajib lulus sebelum merge, aktifkan branch protection di GitHub dan pilih job `test (...) ` sebagai required check. Actions juga harus diaktifkan pada repository.

## Credits

| Field | Value |
| --- | --- |
| Version | v0.1.0 |
| Developer | Ardi Putra |
| AI assistance | Coding fully assisted by AI |
| GitHub | [@ardiputracode](https://github.com/ardiputracode) |
| Source Code | [jiranotificationbot](https://github.com/ardiputracode/jiranotificationbot) |
| License | Internal Use Only |
