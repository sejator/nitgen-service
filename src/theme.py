"""Sistem tema (System / Dark / Light) untuk GUI."""

from __future__ import annotations

DARK_PALETTE = {
    "name": "dark",
    "bg": "#0b1220",
    "card": "#131c31",
    "card2": "#182238",
    "border": "#243049",
    "fg": "#e5edf7",
    "dim": "#7c89a6",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "ok": "#22c55e",
    "warn": "#f59e0b",
    "err": "#ef4444",
    "info": "#06b6d4",
    "err_bg": "#7f1d1d",
    "err_fg": "#fecaca",
    "chip_bg": "#1e3a5f",
    "chip_fg": "#93c5fd",
    "chip_ok_bg": "#14532d",
    "chip_ok_fg": "#bbf7d0",
    "chip_warn_bg": "#78350f",
    "chip_warn_fg": "#fde68a",
    "chip_err_bg": "#7f1d1d",
    "chip_err_fg": "#fecaca",
    "hover": "#243049",
    "scroll_trough": "#0b1220",
    "alt_row": "#0f1830",
}

LIGHT_PALETTE = {
    "name": "light",
    "bg": "#f4f6fb",
    "card": "#ffffff",
    "card2": "#eef2f9",
    "border": "#d8dfeb",
    "fg": "#0f172a",
    "dim": "#5b6b83",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "ok": "#16a34a",
    "warn": "#d97706",
    "err": "#dc2626",
    "info": "#0891b2",
    "err_bg": "#fee2e2",
    "err_fg": "#991b1b",
    "chip_bg": "#dbeafe",
    "chip_fg": "#1e40af",
    "chip_ok_bg": "#dcfce7",
    "chip_ok_fg": "#166534",
    "chip_warn_bg": "#fef3c7",
    "chip_warn_fg": "#92400e",
    "chip_err_bg": "#fee2e2",
    "chip_err_fg": "#991b1b",
    "hover": "#e2e8f0",
    "scroll_trough": "#eef2f9",
    "alt_row": "#f8fafc",
}

_active = dict(DARK_PALETTE)


def set_palette(palette):
    global _active
    _active = dict(palette)


def active() -> dict:
    return _active


def get_pref() -> str:
    try:
        from src.settings import read_env
        v = (read_env().get("UI_THEME") or "system").strip().lower()
        if v in ("system", "dark", "light"):
            return v
    except Exception:
        pass
    return "system"


def detect_system() -> str:
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if int(val) == 1 else "dark"
    except Exception:
        return "dark"


def resolve(pref: str) -> dict:
    if pref == "light":
        return LIGHT_PALETTE
    if pref == "dark":
        return DARK_PALETTE
    return LIGHT_PALETTE if detect_system() == "light" else DARK_PALETTE
