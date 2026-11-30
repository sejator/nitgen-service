"""System tray GUI untuk Nitgen Service Gateway (Windows).

Menyediakan ikon di notification area dengan menu:
  - Tampilkan Aplikasi
  - Buka Folder Data
  - Buka Log
  - Keluar

Modul ini opsional: bila pystray tidak tersedia, aplikasi tetap bisa
jalan headless (lihat main.py).
"""

from __future__ import annotations

import logging
import os
import sys

from src.paths import APP_NAME, app_data_dir, resource_path

logger = logging.getLogger(__name__)


def _load_image():
    try:
        from PIL import Image
    except Exception:
        return None
    for rel in (("assets", "icon.png"), ("assets", "icon.ico")):
        p = resource_path(*rel)
        if os.path.exists(p):
            try:
                return Image.open(p).copy()
            except Exception:
                logger.debug("Gagal memuat icon %s", p, exc_info=True)
    # fallback: gambar sederhana
    img = Image.new("RGB", (64, 64), (15, 92, 158))
    return img


def _open_log():
    log_path = os.path.join(app_data_dir(), "error.log")
    if os.path.exists(log_path):
        try:
            os.startfile(log_path)  # type: ignore[attr-defined]
        except Exception:
            logger.debug("Gagal membuka log", exc_info=True)
    else:
        _open_folder()


def _open_folder():
    try:
        os.startfile(app_data_dir())  # type: ignore[attr-defined]
    except Exception:
        logger.debug("Gagal membuka folder data", exc_info=True)


def create_tray_icon(on_exit, on_show=None):
    """Bangun objek pystray.Icon. on_exit/on_show dipanggil dari menu."""
    try:
        import pystray
        from pystray import Menu, MenuItem as Item
    except Exception:
        logger.info("pystray tidak tersedia; jalan tanpa tray.")
        return None

    image = _load_image()

    def _on_log(icon, item):
        _open_log()

    def _on_folder(icon, item):
        _open_folder()

    def _on_exit(icon, item):
        try:
            on_exit()
        finally:
            icon.stop()

    def _on_show(icon, item):
        if on_show is not None:
            try:
                on_show()
            except Exception:
                logger.debug("on_show gagal", exc_info=True)

    menu = Menu(
        Item("Tampilkan Aplikasi", _on_show, default=True),
        Item("Buka Folder Data", _on_folder),
        Item("Buka Log", _on_log),
        Menu.SEPARATOR,
        Item("Keluar", _on_exit),
    )

    return pystray.Icon(
        "nitgen-service-gateway",
        icon=image,
        title=APP_NAME,
        menu=menu,
    )
