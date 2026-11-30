# Fase 3 — Heartbeat Telegram, /metrics, dan Build Executable

## Fitur baru

### 1. Heartbeat Telegram periodik (`src/heartbeat.py`)

- Thread `heartbeat` mengirim ringkasan kondisi service ke Telegram setiap
  `HEARTBEAT_INTERVAL` detik (default **1800** = 30 menit; `0` = nonaktif).
- Isi: state poller, uptime, umur poll/data terakhir, total poll & rows,
  kirim OK/gagal, retry OK/gagal, antrean retry, error beruntun,
  error terakhir, dan trace terakhir.

### 2. `/metrics` format Prometheus

- `GET /metrics` → text/plain exposition format (counter/gauge ber-prefix `nitgen_`).
- `GET /metrics?format=json` → snapshot mentah (kompatibel dengan versi sebelumnya).
- Metrik utama:
  - `nitgen_healthy` (0/1), `nitgen_poller_state` (0=ok,1=idle,2=running,
    3=starting,4=stuck,5=stopping)
  - `nitgen_polls_total`, `nitgen_rows_processed_total`
  - `nitgen_webhook_sent_ok_total`, `nitgen_webhook_sent_fail_total`
  - `nitgen_retry_sent_ok_total`, `nitgen_retry_sent_fail_total`
  - `nitgen_queue_depth`, `nitgen_consecutive_errors`, `nitgen_uptime_seconds`

### 3. Deteksi "stuck" karena error beruntun

- Poll dianggap `stuck` (→ `/health` 503) bila error beruntun melebihi
  `HEALTH_ERROR_THRESHOLD` (default **3**) walau poll masih berjalan.

## Port default

| Variabel                 | Default     | Catatan                                  |
| ------------------------ | ----------- | ---------------------------------------- |
| `HEALTH_HOST`            | `127.0.0.1` | Hanya bind ke localhost                  |
| `HEALTH_PORT`            | **8787**   | Port jarang dipakai (bukan 80/8080/8090) |
| `HEARTBEAT_INTERVAL`     | `1800`      | Detik; 0 = nonaktif                      |
| `HEALTH_ERROR_THRESHOLD` | `3`         | Ambang error beruntun → stuck            |

Override via `.env` atau environment variable.

## Build executable

```bash
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile \
  --name nitgen-service \
  --hidden-import=pyodbc --hidden-import=dotenv \
  --collect-submodules=pyodbc main.py
# hasil: dist/nitgen-service.exe (~17 MB)
```

## Menjalankan

```bash
./dist/nitgen-service.exe
# atau override port/heartbeat:
HEALTH_PORT=8787 HEARTBEAT_INTERVAL=300 ./dist/nitgen-service.exe
```

Verifikasi:

```bash
curl http://127.0.0.1:8787/health     # 200 sehat / 503 macet
curl http://127.0.0.1:8787/ready      # 200
curl http://127.0.0.1:8787/metrics    # Prometheus
```

## Catatan produksi

- `DEBUG=false` (default): log level ERROR + rotasi `error.log`.
- ODBC driver Microsoft Access harus terpasang di host.
- `MDB_PATH`/`MDB_FILE`/`MDB_PASS` wajib valid agar poll sukses.
