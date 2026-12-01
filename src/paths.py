"""Resolusi path aplikasi (frozen executable vs source).

Saat dibungkus PyInstaller dan di-install ke Program Files (read-only),
data runtime (DB, log, timestamp) ditulis ke %LOCALAPPDATA%\\<AppName>.
"""

from __future__ import annotations

import os
import sys

APP_NAME = "Nitgen Service Gateway"
APP_SLUG = "NitgenServiceGateway"


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def resource_path(*parts: str) -> str:
    """Path ke resource yang dibundel (assets, dsb)."""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def _is_writable_dir(dir_path: str) -> bool:
    try:
        os.makedirs(dir_path, exist_ok=True)
        probe = os.path.join(dir_path, ".write_test_" + str(os.getpid()))
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def app_data_dir() -> str:
    """Folder data runtime yang writable."""
    candidates = []
    override = os.getenv("NITGEN_DATA_DIR")
    if override:
        candidates.append(override)
    if is_frozen():
        for env_key in ("PROGRAMDATA", "LOCALAPPDATA"):
            val = os.getenv(env_key)
            if val:
                candidates.append(os.path.join(val, APP_SLUG))
        candidates.append(os.path.join(os.path.expanduser("~"), "AppData", "Local", APP_SLUG))
    else:
        candidates.append(os.getcwd())
    for cand in candidates:
        if _is_writable_dir(cand):
            return cand
    fallback = os.path.join(os.path.expanduser("~"), APP_SLUG)
    os.makedirs(fallback, exist_ok=True)
    return fallback
