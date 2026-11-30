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


def app_data_dir() -> str:
    """Folder data runtime yang writable."""
    override = os.getenv("NITGEN_DATA_DIR")
    if override:
        path = override
    elif is_frozen():
        # Pakai ProgramData agar konsisten untuk semua user
        base = os.getenv("PROGRAMDATA") or os.getenv("LOCALAPPDATA") or os.path.expanduser("~")
        path = os.path.join(base, APP_SLUG)
    else:
        path = os.getcwd()
    os.makedirs(path, exist_ok=True)
    return path
