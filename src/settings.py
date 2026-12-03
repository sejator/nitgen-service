"""Pengelola file .env (baca/tulis) untuk aplikasi."""

from __future__ import annotations

import os

from src.paths import app_data_dir

ENV_FILE = os.path.join(app_data_dir(), ".env")

# (key, label, kind, secret, group) -- kind: str|int|bool|csv
ENV_FIELDS = [
    ("UI_THEME", "Tema UI (system/dark/light)", "str", False, "Umum"),
    ("WEBHOOK_URLS", "Webhook URLs (pisah koma)", "csv", False, "Webhook"),
    ("SECRET_KEY", "Secret key HMAC", "str", True, "Webhook"),
    ("WEBHOOK_MODE", "Mode webhook (all/failover)", "str", False, "Webhook"),
    ("TELEGRAM_TOKEN", "Telegram bot token", "str", True, "Telegram"),
    ("TELEGRAM_CHAT_ID", "Telegram chat id", "str", False, "Telegram"),
    ("NOTIFY_RESTART", "Notif Telegram: Restart aplikasi", "bool", False, "Telegram"),
    ("NOTIFY_ATTENDANCE", "Notif Telegram: Log absensi", "bool", False, "Telegram"),
    ("NOTIFY_WEBHOOK_ERROR", "Notif Telegram: Error webhook", "bool", False, "Telegram"),
    ("NOTIFY_COOLDOWN_SECONDS", "Cooldown anti-spam notif (detik)", "int", False, "Telegram"),
    ("MDB_PATH", "Path folder MDB", "str", False, "Database MDB"),
    ("MDB_FILE", "Nama file MDB", "str", False, "Database MDB"),
    ("MDB_PASS", "Password MDB", "str", True, "Database MDB"),
    ("POLL_INTERVAL", "Interval poll (detik)", "int", False, "Polling"),
    ("RETRY_INTERVAL", "Interval retry (detik)", "int", False, "Polling"),
    ("MAX_RETRY", "Max retry per item", "int", False, "Polling"),
    ("BACKOFF_BASE", "Backoff base (detik)", "int", False, "Polling"),
    ("BACKOFF_MAX", "Backoff max (detik)", "int", False, "Polling"),
    ("HEALTH_HOST", "Health host", "str", False, "Health"),
    ("HEALTH_PORT", "Health port", "int", False, "Health"),
    ("HEALTH_STALE_SECONDS", "Stale threshold (detik)", "int", False, "Health"),
    ("HEALTH_ERROR_THRESHOLD", "Ambang error beruntun", "int", False, "Health"),
    ("HEARTBEAT_INTERVAL", "Heartbeat Telegram (detik, 0=off)", "int", False, "Heartbeat"),
]


def _parse_env_file(path: str) -> dict:
    result = {}
    if not os.path.exists(path):
        return result
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            result[k] = v
    return result


def read_env() -> dict:
    data = _parse_env_file(ENV_FILE)
    if not data:
        cwd_env = os.path.join(os.getcwd(), ".env")
        if os.path.exists(cwd_env) and cwd_env != ENV_FILE:
            data = _parse_env_file(cwd_env)
    return data


def _quote(value: str) -> str:
    if value == "" or any(c in value for c in ' #"\n'):
        return '"' + value.replace('"', '\\"') + '"'
    return value


def write_env(values: dict) -> str:
    os.makedirs(os.path.dirname(ENV_FILE) or ".", exist_ok=True)
    lines = ["# Nitgen Service Gateway - konfigurasi", ""]
    current_group = None
    for key, _label, _kind, _secret, group in ENV_FIELDS:
        if group != current_group:
            lines.append("# " + group)
            current_group = group
        val = values.get(key, "")
        lines.append(key + "=" + _quote(str(val)))
    with open(ENV_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return ENV_FILE


def export_env(target_path: str) -> str:
    """Salin file .env ke target_path (format .env)."""
    values = read_env()
    os.makedirs(os.path.dirname(target_path) or ".", exist_ok=True)
    lines = ["# Nitgen Service Gateway - konfigurasi", ""]
    current_group = None
    for key, _label, _kind, _secret, group in ENV_FIELDS:
        if group != current_group:
            lines.append("# " + group)
            current_group = group
        lines.append(key + "=" + _quote(str(values.get(key, ""))))
    with open(target_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return target_path


def import_env(source_path: str) -> dict:
    """Baca file .env dari source_path dan terapkan ke ENV_FILE.

    Hanya key yang terdaftar di ENV_FIELDS yang akan diambil.
    Return dict berisi nilai yang diimpor.
    """
    raw = _parse_env_file(source_path)
    allowed = {f[0] for f in ENV_FIELDS}
    values = {k: v for k, v in raw.items() if k in allowed}
    current = read_env()
    current.update(values)
    write_env(current)
    return values
