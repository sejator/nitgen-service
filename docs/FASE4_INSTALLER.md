# Fase 4 — GUI Tray, Rename, dan Installer Windows

## Ringkasan

- **Nama aplikasi:** _Nitgen Service Gateway_ (sebelumnya _Nitgen Service Auto Run_).
- **Executable:** `NitgenServiceGateway.exe`
- **Installer:** `dist/NitgenServiceGateway-Setup.exe` (~25 MB, Inno Setup 6).
- **Uninstaller:** `unins000.exe` di folder instalasi + entri _Programs and Features_.
- **Kompatibel:** Windows 10 / 11 x64 (`MinVersion=10.0` di installer).

## GUI Tray (`src/tray.py`)

Ikon di notification area dengan menu:

| Item                                       | Aksi                                                             |
| ------------------------------------------ | ---------------------------------------------------------------- |
| **Buka Dashboard** (default, double-click) | Buka `http://127.0.0.1:8787/health` di browser                  |
| **Buka Folder Data**                       | Buka `%PROGRAMDATA%\NitgenServiceGateway`                        |
| **Buka Log**                               | Buka `error.log` (fallback ke dashboard bila belum ada)          |
| **Keluar**                                 | Graceful shutdown (stop_event, join threads, stop health server) |

Fallback headless via env `NITGEN_NO_TRAY=1`.

## Path data runtime

Saat dijalankan sebagai executable (frozen):

```
%PROGRAMDATA%\NitgenServiceGateway\
  ├── finger_log.db   (SQLite antrean retry)
  └── timestamp.txt   (watermark polling)
```

Override via env `NITGEN_DATA_DIR`.

## Alur instalasi

1. Jalankan `NitgenServiceGateway-Setup.exe`.
2. Pilih opsi (default):
   - **Buat ikon di Desktop**
   - **Jalankan otomatis saat Windows login** (HKLM Run)
3. Installer menyalin ke `C:\Program Files\Nitgen Service Gateway\`.
4. Start Menu + Desktop shortcut dibuat otomatis.

Instalasi diam-diam:

```powershell
NitgenServiceGateway-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

## Uninstalasi

Tiga cara setara:

1. **Start Menu → Uninstall Nitgen Service Gateway**.
2. **Settings → Apps → Nitgen Service Gateway → Uninstall**.
3. **Control Panel → Programs and Features**.

Uninstaller otomatis mematikan proses, menghapus folder instalasi + shortcut,
menghapus `%PROGRAMDATA%\NitgenServiceGateway`, dan membersihkan entri autostart.

Uninstalasi diam-diam:

```powershell
"C:\Program Files\Nitgen Service Gateway\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES
```

## Build ulang

```bash
python -m pip install -r requirements.txt pyinstaller pystray
python -m PyInstaller --noconfirm --clean --onefile \
  --name NitgenServiceGateway --icon assets/icon.ico \
  --hidden-import=pyodbc --hidden-import=dotenv --hidden-import=pystray \
  --collect-submodules=pyodbc --add-data "assets;assets" main.py

"<path>\Inno Setup 6\ISCC.exe" installer\nitgen-service-webhook.iss
```

## Verifikasi pasca-install

```powershell
Get-Process NitgenServiceGateway -ErrorAction SilentlyContinue
curl http://127.0.0.1:8787/ready
curl http://127.0.0.1:8787/health
curl http://127.0.0.1:8787/metrics
dir $env:PROGRAMDATA\NitgenServiceGateway
```
