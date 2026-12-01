# Nitgen Service Gateway

Aplikasi Windows untuk membaca data fingerprint dari database MDB (Access) dan mengirimkannya ke webhook secara realtime. Dilengkapi GUI dashboard, konfigurasi in-app, monitoring health, dan installer siap pakai.

## Fitur Utama

- Polling otomatis database MDB (Access) dengan interval yang bisa diatur
- Kirim ke webhook dengan signature HMAC-SHA256 + trace-id
- Antrean retry di SQLite dengan exponential backoff + jitter
- GUI desktop modern (4 tab: Dashboard, Settings, Database, Query)
- Tab Query membaca log absensi langsung dari MDB (NGAC_LOG) berdasarkan rentang tanggal + NIP/PIN, lalu bisa dikirim ulang ke webhook (gagal otomatis masuk antrean retry)
- Export / Import konfigurasi (.env)
- System tray (sembunyikan/keluarkan aplikasi)
- Health endpoint HTTP di localhost:8787 (/health, /ready, /metrics Prometheus)
- Heartbeat Telegram periodik
- Installer & uninstaller Windows (Inno Setup) + shortcut Start Menu/Desktop

## Persyaratan

- Windows 10 / 11 (64-bit)
- Microsoft Access Database Engine (ODBC driver: Microsoft Access Driver (_.mdb, _.accdb))
- File database MDB fingerprint yang valid
- (Opsional) Bot Telegram untuk notifikasi/heartbeat

## Instalasi Cepat

1. Salin file `NitgenServiceGateway-Setup.exe`
2. Klik dua kali untuk menjalankan installer
3. Ikuti wizard:
   - Folder instalasi (default: `C:\Program Files\Nitgen Service Gateway`)
   - Centang **Buat ikon di Desktop** (opsional)
   - Centang **Jalankan otomatis saat Windows login** (opsional)
4. Klik Install, lalu Finish

Setelah terinstall, ikon aplikasi muncul di Start Menu dengan nama **Nitgen Service Gateway** dan bisa dicari dari pencarian Windows.

### Instalasi Diam-diam (Massal)

Jalankan dari Command Prompt (Administrator):

```
NitgenServiceGateway-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

## Konfigurasi Awal

Setelah aplikasi berjalan, buka jendela GUI dan masuk ke tab **Settings**. Semua nilai tersimpan di `C:\ProgramData\NitgenServiceGateway\.env`.

### Umum

- **Debug**: True/False

### Webhook

- **Webhook URLs**: satu atau lebih URL dipisahkan koma
- **Secret key HMAC**: kunci signature payload

### Telegram

- **Telegram bot token**: dari @BotFather
- **Telegram chat id**: ID chat/grup tujuan

### Database MDB

- **Path folder MDB**: contoh `E:/Program_Files_2024/Access Manager/DB/`
- **Nama file MDB**: contoh `NITGENDATABASE.mdb`
- **Password MDB**: password file Access (jika ada)

### Polling

- **Interval poll (detik)**: default 20
- **Interval retry (detik)**: default 60
- **Max retry per item**: default 3
- **Backoff base / max**: default 15 / 3600 detik

### Health

- **Health host**: default 127.0.0.1
- **Health port**: default 8787
- **Stale threshold**: default 120 detik
- **Ambang error beruntun**: default 3

### Heartbeat

- **Heartbeat Telegram (detik)**: default 1800 (30 menit). Isi 0 untuk nonaktif.

Klik **Simpan**, lalu restart aplikasi agar konfigurasi baru berlaku.

## Menggunakan Aplikasi

### Tab Dashboard

Menampilkan status live:

- State poller: SEHAT, IDLE, BERJALAN, STARTING, MACET, SHUTDOWN
- Metrik: uptime, poll terakhir, data terakhir, total poll/rows, durasi, kirim OK/Gagal, retry OK/Gagal, antrean
- Banner error muncul otomatis bila ada error terakhir
- Tombol: Refresh, Log, Folder Data, Sembunyikan, Keluar

### Tab Settings

Edit semua variabel .env tanpa perlu buka file manual. Field sensitif (SECRET_KEY, token, password) ditampilkan sebagai bintang.

### Tab Database

Melihat 200 baris terbaru dari tabel logs (antrean retry) di SQLite: ID, Timestamp, Retry, Next Attempt, Webhook URL, Trace. Tombol Buka File DB membuka file .db di SQLite browser default.

### System Tray

Klik ikon di notification area:

- Tampilkan Aplikasi - buka jendela GUI
- Buka Folder Data - buka C:\ProgramData\NitgenServiceGateway
- Buka Log - buka error.log
- Keluar - shutdown aplikasi

### Endpoint HTTP

```
GET http://localhost:8787/health    # 200 sehat / 503 macet
GET http://localhost:8787/ready     # 200 selalu
GET http://localhost:8787/metrics   # format Prometheus
```

## Lokasi File Data

```
C:\ProgramData\NitgenServiceGateway\
  .env              (konfigurasi)
  finger_log.db     (SQLite antrean retry)
  timestamp.txt     (watermark polling)
  error.log         (log error, mode produksi)
```

## Uninstall

Tiga cara setara:

1. Start Menu -> Uninstall Nitgen Service Gateway
2. Settings -> Apps -> Nitgen Service Gateway -> Uninstall
3. Control Panel -> Programs and Features

Uninstaller otomatis mematikan proses, menghapus folder instalasi, shortcut, data di ProgramData, dan entri autostart.

Uninstall diam-diam:

```
"C:\Program Files\Nitgen Service Gateway\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES
```

## Menjalankan dari Source (Developer)

```
git clone <repo> nitgen-service
cd nitgen-service
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Mode headless (tanpa GUI, cocok untuk server):

```
set NITGEN_NO_TRAY=1
python main.py
```

## Build Ulang Exe & Installer

```
pip install pyinstaller pystray
python -m PyInstaller --noconfirm --clean --onefile --windowed --name NitgenServiceGateway --icon assets/icon.ico --hidden-import=pyodbc --hidden-import=dotenv --hidden-import=pystray --collect-submodules=pyodbc --add-data "assets;assets" main.py

"C:\Users\<user>\AppData\Local\Programs\Inno Setup 6\ISCC.exe" installer\nitgen-service-webhook.iss
```

Hasil: `dist/NitgenServiceGateway.exe` dan `dist/NitgenServiceGateway-Setup.exe`.

## Troubleshooting

### State MACET, error ODBC "is not a valid path"

Path atau nama file MDB salah. Buka tab Settings, perbaiki **Path folder MDB** dan **Nama file MDB**, klik Simpan, lalu restart aplikasi.

### Tidak muncul jendela GUI saat klik aplikasi

Cek di system tray (pojok kanan bawah), mungkin aplikasi sedang disembunyikan. Klik kanan ikon -> Tampilkan Aplikasi.

### Telegram error 429 Too Many Requests

Bot Telegram kena rate limit. Tunggu beberapa menit atau perbesar HEARTBEAT_INTERVAL di tab Settings.

### /health mengembalikan 503

Poller macet: error beruntun melewati ambang, atau poll tidak selesai melewati stale threshold. Cek error terakhir di tab Dashboard.

### Port 8787 sudah dipakai

Ubah HEALTH_PORT di tab Settings (mis. 18091), Simpan, restart aplikasi.

## Lisensi

Internal use.

## Cara Menjalankan Skrip Build (`build.ps1` & `build.bat`)

Kedua skrip berada di root direktori proyek untuk membersihkan folder `build/` dan `dist/` lama, membangun executable (`NitgenServiceGateway.exe`) dengan PyInstaller, lalu mengompilasi installer (`NitgenServiceGateway-Setup.exe`) menggunakan Inno Setup 6 (`ISCC.exe`).

### Prasyarat

- Python terpasang dan dapat diakses lewat perintah `python` (dengan PyInstaller dan dependensi proyek terpasang).
- Inno Setup 6 terpasang di `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`.
- File `NitgenServiceGateway.spec` dan `installer\nitgen-service-gateway.iss` tersedia di lokasi yang sesuai.

### 1. Menjalankan `build.bat` (CMD / Klik Ganda)

```cmd
cd /d D:\dekatama\nitgen-service
build.bat
```

### 2. Menjalankan `build.ps1` (PowerShell)

```powershell
Set-Location D:\dekatama\nitgen-service
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

### Verifikasi Hasil Build

Pastikan artefak berikut terbentuk di folder `dist\`:

- `dist\NitgenServiceGateway.exe`
- `dist\NitgenServiceGateway-Setup.exe`
