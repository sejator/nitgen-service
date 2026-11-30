# Rencana Pengembangan: Nitgen Service Desktop Application

> Dokumen ini menjabarkan rencana pengembangan aplikasi desktop untuk Nitgen Service (pembaca MDB Nitgen lama + webhook). Disusun berdasarkan kondisi codebase saat ini (`main.py`, `src/*`, `env`, `requirements.txt`).

## 0. Ringkasan Eksekutif

Kondisi saat ini: worker headless (`main.py`) dijalankan sebagai Windows service via NSSM, polling MDB Access tiap 20 detik, mengirim webhook ber-HMAC, dengan fallback outbox SQLite. Belum ada GUI, heartbeat, auto-recovery, query console, maupun installer.

Target: aplikasi desktop Windows (GUI + tray) yang mengawasi, mengonfigurasi, dan mengoperasikan worker tersebut, plus paket instalasi.

**Stack:** PySide6 (GUI) + worker sebagai child process yang diawasi supervisor + control API lokal (FastAPI di 127.0.0.1) + SQLite WAL + pyodbc/Access.

## 1. Asesmen Kondisi Saat Ini

| Area       | Sudah ada                                    | Gap                                                           |
| ---------- | -------------------------------------------- | ------------------------------------------------------------- |
| Service    | `main.py` + 2 thread (poller, retry), NSSM   | Tidak ada start/stop/restart terprogram, tidak ada status API |
| Config     | `.env` via dotenv (`src/config.py`)          | Tanpa validasi, tanpa editor GUI                              |
| DB         | pyodbc (MDB) + SQLite outbox                 | Koneksi per operasi, tanpa timeout, tanpa WAL                 |
| Pipeline   | Poll 20s, `TOP 30`, HMAC-SHA256, retry queue | Urutan tidak dijamin, tanpa dedup, timestamp rapuh            |
| Monitoring | Telegram saat start, `error.log`             | Tanpa heartbeat, tanpa deteksi idle, tanpa metrik             |
| Recovery   | `sleep(180)` saat exception                  | Tidak ada watchdog / auto-restart                             |
| Query UI   | -                                            | Belum ada                                                     |
| Packaging  | Manual Python + NSSM                         | Belum ada installer                                           |
| Docs       | README (NSSM)                                | Belum ada user guide & troubleshooting                        |

### Bug / tech-debt wajib diperbaiki (Fase 0)

1. **Race condition `HEADERS`** (`src/webhook.py:18`) - dict module-level dimutasi dari thread poller dan thread retry bersamaan sehingga signature bisa tertukar. Bug nyata.
2. **`write_last_timestamp` di `finally` per-URL** (`webhook.py:68`) - timestamp maju walau URL pertama gagal.
3. **`create_db()` salah kondisi** (`database.py:35`) - tabel hanya dibuat jika folder `db` belum ada.
4. **SQLite tanpa WAL/timeout** - risiko `database is locked`.
5. **`find_pooling` menelan exception** - tidak bisa membedakan 'tidak ada data' vs error.
6. **`asyncio.run()` per pesan Telegram** - `async_send_to_telegram` sebenarnya blocking.
7. `MAX_RETRY` diinterpolasi ke SQL sebagai string - harus int + parameter binding.
8. `stop_event` tidak pernah di-set saat thread error - shutdown tidak bersih.
9. Hygiene repo: `gitignore` tanpa titik, `README.pdf`, XML Task Scheduler belum di-track.

<!-- PART2 -->

## 2. Arsitektur Target

    NitgenDesktop (PySide6, tray + window)
      Dashboard | Settings | Query Console | Logs | Diagnostics
      Supervisor: spawn/monitor/restart worker, backoff, notifikasi
            | HTTP 127.0.0.1 (token)      | subprocess
            v                             v
    NitgenWorker (python -m nitgen_worker)
      - control API (FastAPI/uvicorn, 127.0.0.1, token auth)
      - Poller thread     : ODBC -> normalisasi -> outbox
      - Dispatcher thread : outbox -> webhook + HMAC
      - Retry thread      : outbox gagal -> retry + backoff
      - Watchdog thread   : heartbeat 5s, deteksi stall/idle
      - Structured logging (JSON lines, rotasi)
            | pyodbc            | sqlite3 WAL
       NITGENDBAC.mdb      db/finger_log.db

Keputusan desain:

- Worker sebagai proses terpisah agar start/stop/restart bersih dan crash GUI tidak mematikan pipeline.
- Kontrak antar-proses: control API HTTP 127.0.0.1 + token acak per sesi (dikirim via argumen spawn). GET /health juga bisa dipakai monitoring eksternal.
- Heartbeat ganda: in-memory (/health) dan run/status.json (atomic write).
- Path lama (env, timestamp.txt, db/finger_log.db, error.log) dipertahankan agar drop-in upgrade.

### Endpoint control API

| Method | Path                | Fungsi                                                                                         |
| ------ | ------------------- | ---------------------------------------------------------------------------------------------- |
| GET    | /health             | status, uptime, last_poll_at, last_poll_ms, last_row_at, queue_depth, sent_ok/fail, last_error |
| POST   | /control/shutdown   | shutdown graceful                                                                              |
| POST   | /control/reload     | reload .env tanpa restart proses                                                               |
| GET    | /logs?tail=N&level= | tail log terstruktur                                                                           |
| POST   | /query              | eksekusi SQL (read-only guard)                                                                 |
| POST   | /selftest           | tes MDB, webhook, Telegram                                                                     |

## 3. Desain per Requirement

### 3.1 UI Configuration

- Tab Settings memuat seluruh variabel env; path picker untuk MDB_PATH/MDB_FILE; validasi driver pyodbc.drivers().
- Daftar webhook (add/remove); SECRET_KEY dan MDB_PASS di-mask dengan tombol reveal.
- Tombol Test per seksi memanggil /selftest.
- Save menulis .env secara atomic lalu /control/reload.
- Validasi via pydantic-settings, error inline (bukan crash saat start).

### 3.2 Service Functionality

- Supervisor memegang lifecycle worker; status badge: Running/Idle/Degraded/Stopped/Error.
- Tetap kompatibel sebagai Windows Service (NSSM) untuk deployment tanpa GUI.
- Graceful shutdown: stop_event.set() -> join thread dengan timeout -> flush outbox dan timestamp.
- Klasifikasi error ODBC (driver hilang, file terkunci, password salah, timeout) dengan pesan actionable.

### 3.3 Error & Running Status Monitoring

- Dashboard: badge status, last successful poll, sparkline baris terkirim/jam, kedalaman outbox, jumlah retry, 5 error terakhir.
- Tray icon berwarna (hijau/kuning/merah) + balloon notification saat transisi status.
- Notifikasi Telegram event-based (start, stop, error kritis, auto-restart).
- Log viewer dengan filter level dan pencarian, tombol buka folder log.

### 3.4 Automatic Recovery

Definisi idle/stall (konfigurabel):

- now - last_poll_completed_at > IDLE_TIMEOUT (default 120s), atau
- exception poll berturut-turut >= MAX_CONSECUTIVE_ERRORS (default 5), atau
- /health tidak merespons dalam 10s.

Aksi supervisor:

1. Log + notifikasi event AUTO_RESTART (alasan, uptime, restart ke-N).
2. Stop graceful (timeout 10s) lalu kill jika perlu.
3. Spawn ulang dengan exponential backoff (5s/15s/60s/300s, reset setelah 10 menit sehat).
4. Jika melebihi MAX_RESTARTS_PER_HOUR (default 10) -> status DEGRADED, auto-restart berhenti.

Watchdog internal worker juga me-restart thread yang macet (kasus ringan).

### 3.5 SQL Query Console

- Pemilih database: SQLite lokal dan MDB Nitgen (read-only).
- Editor SQL dengan highlight dan Run (Ctrl+Enter), limit baris (default 1000), timeout 30s, dieksekusi di QThread.
- Hasil di QTableView dengan paginasi, copy cell, export CSV/Excel.
- Pengaman read-only dua lapis: (a) parser hanya satu statement diawali SELECT/WITH, tolak keyword DML/DDL; (b) query MDB dijalankan pada salinan file di temp.
- Error SQL ditampilkan di panel bawah dengan posisi baris/kolom bila tersedia.

### 3.6 Testing & Bug Reporting

Testing:

- Unit (pytest): HMAC, pemilihan baris retry, SQL guard, parsing timestamp, validasi config, klasifikasi error.
- Integrasi: fixture MDB kecil dan fake HTTP server (pytest-httpserver) untuk signature, retry, outbox.
- Regression test isu idle: poller palsu yang hang -> assert supervisor restart < 5s.
- Chaos/soak: putus ODBC, blokir jaringan, kunci SQLite, 24 jam.
- CI GitHub Actions windows-latest; tes butuh Access Driver ditandai windows-local.

Bug reporting:

- Menu Report Bug -> dialog dan bundel otomatis: status.json, 200 baris log terakhir, config ter-redact, versi OS/Python/driver -> reports/report-YYYYMMDD-HHMMSS.zip.
- Opsi simpan lokal / email / upload ke FEEDBACK_URL.
- Template issue dan CHANGELOG.md.

### 3.7 Deployment

- PyInstaller --onedir dua target: NitgenService.exe (worker) dan NitgenDesktop.exe (GUI).
- Inno Setup: Program Files, shortcut, opsi autorun saat login vs Windows Service (NSSM dibundel), uninstaller yang mempertahankan db/ secara opsional.
- Deteksi Access Database Engine saat instalasi; peringatan bitness (32 vs 64-bit harus sama dengan Python).
- Version stamping, packaging/build.ps1, smoke test VM Windows 10/11 bersih. Code signing opsional.

### 3.8 Documentation

- README.md (update): quickstart.
- docs/USER_GUIDE.md, docs/ADMIN_GUIDE.md, docs/TROUBLESHOOTING.md, docs/ARCHITECTURE.md, docs/API.md, CHANGELOG.md.
- Troubleshooting mencakup: driver ODBC hilang/salah bitness, MDB terkunci, signature mismatch, Telegram 401, timestamp macet, outbox menumpuk, restart loop.

## 4. Struktur Proyek Target

    nitgen-service/
    +- main.py                      # launcher tipis -> nitgen_worker.cli
    +- pyproject.toml               # ganti requirements.txt (pin versi)
    +- nitgen_worker/
    |  +- cli.py, service.py, api.py, watchdog.py, config.py, logging_setup.py
    |  +- db/ (access.py, sqlite.py)
    |  +- pipeline/ (poller.py, dispatcher.py, retry.py, timestamp.py, outbox.py)
    +- nitgen_desktop/
    |  +- app.py, supervisor.py, api_client.py
    |  +- views/ (dashboard, settings, query, logs, diagnostics)
    |  +- widgets/
    +- tests/ (unit, integration, fixtures, chaos)
    +- packaging/ (gui.spec, worker.spec, installer.iss, build.ps1)
    +- docs/

## 5. Skema Konfigurasi (pydantic-settings)

| Key                    | Tipe          | Default     | Catatan                   |
| ---------------------- | ------------- | ----------- | ------------------------- |
| DEBUG                  | bool          | false       |                           |
| WEBHOOK_URLS           | list[HttpUrl] | -           | min 1, validasi           |
| SECRET_KEY             | str           | -           | min 16 karakter           |
| TELEGRAM_TOKEN/CHAT_ID | str?          | -           | opsional                  |
| MDB_PATH/MDB_FILE      | path          | -           | file harus ada saat start |
| MDB_PASS               | str?          | -           |                           |
| MAX_RETRY              | int           | 3           | 0-10                      |
| POLL_INTERVAL          | int           | 20          | baru                      |
| RETRY_INTERVAL         | int           | 60          | baru                      |
| IDLE_TIMEOUT           | int           | 120         | baru                      |
| MAX_CONSECUTIVE_ERRORS | int           | 5           | baru                      |
| MAX_RESTARTS_PER_HOUR  | int           | 10          | baru                      |
| API_PORT / API_TOKEN   | int/str       | 8765 / acak | baru                      |
| FEEDBACK_URL           | HttpUrl?      | -           | upload bug report         |

Tambahkan CONFIG_VERSION untuk migrasi .env lama tanpa memutus instalasi existing.

## 6. Fase Pelaksanaan

| Fase                    | Durasi   | Deliverable                                                                                                                                                |
| ----------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0 - Stabilisasi         | 1 minggu | Restrukturisasi ke nitgen_worker/, perbaikan 9 bug, WAL + outbox WAL-safe, pydantic config, structured logging, run/status.json, tes regresi HMAC & outbox |
| 1 - Control Plane       | 1 minggu | Control API + token auth, graceful shutdown, watchdog internal, supervisor + backoff, deteksi idle, event notifier                                         |
| 2 - GUI Inti            | 2 minggu | Shell PySide6, tray, Dashboard, Settings (+selftest), Log viewer, i18n ID/EN                                                                               |
| 3 - Query Console       | 1 minggu | Editor SQL, SQL guard, eksekusi thread, tabel hasil, export, query MDB via salinan                                                                         |
| 4 - QA & Feedback       | 1 minggu | Suite pytest + CI, regression idle, soak 24 jam, dialog Report Bug + bundel diagnostik                                                                     |
| 5 - Packaging           | 1 minggu | PyInstaller 2 target, Inno Setup, deteksi ACE driver, smoke test VM bersih                                                                                 |
| 6 - Dokumentasi & Rilis | 1 minggu | 6 dokumen, UAT, tag v1.0.0                                                                                                                                 |

Total sekitar 8 minggu (1 developer). Fase 0-1 bisa dirilis lebih dulu sebagai worker v2 tanpa GUI (auto-recovery + observability).

## 7. Risiko & Mitigasi

| Risiko                                    | Dampak                     | Mitigasi                                                          |
| ----------------------------------------- | -------------------------- | ----------------------------------------------------------------- |
| Driver ACE tidak terpasang / beda bitness | Worker tidak bisa baca MDB | Deteksi saat install, pesan jelas, fallback 32-bit terdokumentasi |
| File MDB dikunci aplikasi Nitgen          | Query console & poll gagal | Query console pakai salinan; poller retry + klasifikasi error     |
| Antivirus memblokir PyInstaller           | Instalasi gagal            | --onedir, code signing, dokumentasi whitelist                     |
| Outbox menumpuk saat webhook down lama    | Disk penuh                 | Batas ukuran + alert dashboard + kebijakan retensi                |
| Perubahan .env merusak instalasi lama     | Service gagal start        | CONFIG_VERSION + migrasi + .env.bak saat save                     |
| Akses konkuren SQLite                     | database is locked         | WAL + timeout=30 + single-writer (dispatcher)                     |

## 8. Kriteria Penerimaan (v1.0)

1. Start/Stop/Restart dari GUI tercermin di status dalam <= 3 detik.
2. Poll loop macet > IDLE_TIMEOUT -> worker otomatis di-restart, event tampil di dashboard & Telegram.
3. Semua payload webhook lolos verifikasi HMAC (diuji integrasi), termasuk saat poller & retry berjalan bersamaan.
4. Query console mengembalikan <= limit baris untuk SELECT dan menolak statement non-SELECT dengan pesan jelas.
5. Installer berhasil di VM Windows 10/11 bersih hanya dengan ACE Redistributable terpasang.
6. Soak test 24 jam: nol database is locked, nol restart tak terduga, antrean outbox kembali ke 0 setelah jaringan pulih.
7. Report Bug menghasilkan ZIP yang bisa direproduksi engineer tanpa menanyakan info tambahan.
