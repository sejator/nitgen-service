import os
import sys
import ctypes
import logging
import platform
import getpass
import json
import threading
from time import sleep
from datetime import datetime
from logging.handlers import RotatingFileHandler

from src.webhook import WebhookSender
from src.database import DatabaseConnection
from src.config import POLL_INTERVAL, RETRY_INTERVAL, WEBHOOK_URLS
from src.fingerprint_handler import FingerprintHandler
from src.timestamp import TimestampManager
from src.health import HealthMonitor
from src.health_server import HealthServer
from src.heartbeat import heartbeat_loop
from src.paths import APP_NAME, APP_SLUG, app_data_dir

MUTEX_NAME = "Global\\NitgenServiceGateway_SingleInstance"
ERROR_MAX_BYTES = 10**6
ERROR_BACKUP_COUNT = 3

LOG_FILE = os.path.join(app_data_dir(), "error.log")
LOG_LEVEL = logging.ERROR
LOG_FORMAT = "%(asctime)s - %(levelname)s - %(message)s"

_file_handler: RotatingFileHandler | None = None
_single_instance_handle = None

if LOG_FILE:
    try:
        handler = RotatingFileHandler(LOG_FILE, maxBytes=ERROR_MAX_BYTES, backupCount=ERROR_BACKUP_COUNT, encoding="utf-8")
    except OSError:
        fallback_dir = os.path.join(os.getenv("LOCALAPPDATA") or os.path.expanduser("~"), APP_SLUG)
        os.makedirs(fallback_dir, exist_ok=True)
        handler = RotatingFileHandler(os.path.join(fallback_dir, "error.log"), maxBytes=ERROR_MAX_BYTES, backupCount=ERROR_BACKUP_COUNT, encoding="utf-8")
    _file_handler = handler
    logging.basicConfig(handlers=[handler], level=LOG_LEVEL, format=LOG_FORMAT)
else:
    logging.basicConfig(level=LOG_LEVEL, format=LOG_FORMAT)

logger = logging.getLogger(__name__)

stop_event = threading.Event()


def acquire_single_instance() -> bool:
    """Pastikan hanya satu instance aplikasi berjalan via Windows named mutex."""
    global _single_instance_handle
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.GetLastError.argtypes = []
    kernel32.GetLastError.restype = ctypes.c_ulong

    ERROR_ALREADY_EXISTS = 183
    # Coba namespace Global (butuh admin); bila gagal, pakai Local agar
    # autostart user-biasa tetap terdeteksi (mencegah tray ganda).
    for name in (MUTEX_NAME, "Local\\NitgenServiceGateway_SingleInstance"):
        try:
            handle = kernel32.CreateMutexW(None, True, name)
            last_err = kernel32.GetLastError()
            if not handle:
                logger.warning(f"Gagal membuat mutex {name} (error={last_err})")
                continue
            _single_instance_handle = handle
            if last_err == ERROR_ALREADY_EXISTS:
                logger.warning(f"Instance lain sudah berjalan (mutex={name})")
                try:
                    kernel32.ReleaseMutex(handle)
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
                _single_instance_handle = None
                return False
            return True
        except Exception:
            logger.exception(f"Gagal memeriksa single-instance mutex {name}")
    # Semua cara gagal: izinkan jalan agar aplikasi tidak mati total.
    logger.warning("Single-instance tidak dapat diverifikasi; melanjutkan.")
    return True


def _release_single_instance() -> None:
    global _single_instance_handle
    handle = _single_instance_handle
    _single_instance_handle = None
    if os.name != "nt" or not handle:
        return
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel32.ReleaseMutex.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)
    except Exception:
        logger.debug("Gagal melepas single-instance mutex", exc_info=True)


def _make_file_handler(primary_log: str) -> RotatingFileHandler:
    """Buat RotatingFileHandler baru dengan fallback ke direktori lokal."""
    try:
        return RotatingFileHandler(
            primary_log,
            maxBytes=ERROR_MAX_BYTES,
            backupCount=ERROR_BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError:
        fallback_dir = os.path.join(
            os.getenv("LOCALAPPDATA") or os.path.expanduser("~"), APP_SLUG
        )
        os.makedirs(fallback_dir, exist_ok=True)
        return RotatingFileHandler(
            os.path.join(fallback_dir, "error.log"),
            maxBytes=ERROR_MAX_BYTES,
            backupCount=ERROR_BACKUP_COUNT,
            encoding="utf-8",
        )


def clear_error_logs() -> tuple[bool, str]:
    """Kosongkan error.log dan hapus file rotasi error.log.* secara aman.

    Saat aplikasi berjalan, RotatingFileHandler memegang handle file sehingga
    truncate langsung ke file bisa gagal (terkunci di Windows) atau tidak
    berefek karena stream dibuka mode append. Pendekatan yang benar:
    tutup handler -> hapus file -> buat handler baru.
    """
    global _file_handler
    targets: list[str] = []
    primary_log = _file_handler.baseFilename if _file_handler is not None else LOG_FILE
    if primary_log:
        targets.append(primary_log)
        log_dir = os.path.dirname(primary_log) or "."
        base_name = os.path.basename(primary_log)
        if os.path.isdir(log_dir):
            for name in sorted(os.listdir(log_dir)):
                if name.startswith(base_name + "."):
                    targets.append(os.path.join(log_dir, name))

    root_logger = logging.getLogger()
    removed_backups = 0
    errors: list[str] = []

    _log_lock = getattr(logging, "_lock", None)
    if _log_lock is not None:
        _log_lock.acquire()
    try:
        # 1) Tutup semua FileHandler agar file tidak terkunci di Windows.
        file_handlers = [
            h for h in list(root_logger.handlers) if isinstance(h, logging.FileHandler)
        ]
        if _file_handler is not None and _file_handler not in file_handlers:
            file_handlers.append(_file_handler)
        for h in file_handlers:
            try:
                h.acquire()
                try:
                    try:
                        h.flush()
                    except Exception:
                        pass
                    h.close()
                finally:
                    try:
                        h.release()
                    except Exception:
                        pass
            except Exception:
                logger.debug("gagal menutup handler saat clear log", exc_info=True)

        # 2) Hapus file utama + file rotasi.
        for path in targets:
            if not os.path.exists(path):
                continue
            try:
                os.remove(path)
                if path != primary_log:
                    removed_backups += 1
            except OSError as exc:
                errors.append(f"{os.path.basename(path)}: {exc}")

        # 3) Buat handler baru (file error.log kosong).
        new_handler = None
        if primary_log:
            try:
                new_handler = _make_file_handler(primary_log)
                new_handler.setFormatter(logging.Formatter(LOG_FORMAT))
                new_handler.setLevel(LOG_LEVEL)
            except Exception as exc:
                errors.append(f"gagal membuat handler baru: {exc}")

        # 4) Ganti handler di root logger.
        if new_handler is not None:
            for h in list(root_logger.handlers):
                if isinstance(h, logging.FileHandler):
                    root_logger.removeHandler(h)
            root_logger.addHandler(new_handler)
            _file_handler = new_handler
        else:
            _file_handler = None
    finally:
        if _log_lock is not None:
            _log_lock.release()

    if errors:
        return False, "; ".join(errors)
    if removed_backups:
        return True, f"error.log dikosongkan ({removed_backups} file rotasi dihapus)."
    return True, "error.log berhasil dikosongkan."


def retry_send_webhook():
    while not stop_event.is_set():
        try:
            WebhookSender.retry_send_to_webhook()
        except Exception as e:
            logger.error(f"Error sending webhook: {e}")
            stop_event.wait(RETRY_INTERVAL)
            continue
        stop_event.wait(RETRY_INTERVAL)


def _resolve_poll_watermark():
    """Batas bawah query MDB: watermark paling tertinggal antar URL.

    Data yang belum sampai ke URL lambat tetap diambil ulang; URL yang sudah
    maju dilewati di _dispatch_payload sehingga tidak dobel.
    """
    urls = list(WEBHOOK_URLS)
    if urls:
        raw = TimestampManager.read_min_watermark(urls)
        if raw:
            try:
                return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
            except Exception:
                logger.warning(f"Watermark per-URL tidak valid: {raw!r}")
    return TimestampManager.read_last_timestamp()


def read_mdb_file():
    while not stop_event.is_set():
        HealthMonitor.poll_started()
        try:
            last_timestamp = _resolve_poll_watermark()
            result = FingerprintHandler.find_pooling(last_timestamp)
            HealthMonitor.poll_completed(
                status=result.status,
                rows=result.rows_processed,
                duration_ms=result.duration_ms,
                error=result.error,
                trace_id=result.trace_id,
            )
            if result.status == "error":
                stop_event.wait(RETRY_INTERVAL)
                continue
        except Exception as e:
            logger.exception("Unexpected error in poll loop")
            HealthMonitor.poll_completed(
                status="error",
                rows=0,
                duration_ms=0,
                error=f"{type(e).__name__}: {e}",
            )
            stop_event.wait(RETRY_INTERVAL)
            continue
        logger.debug(f"Delay {POLL_INTERVAL} detik...")
        stop_event.wait(POLL_INTERVAL)


def log_service_info():
    service_info = json.dumps(
        {
            "service": APP_NAME,
            "os": platform.system(),
            "user": getpass.getuser(),
            "timestamp": datetime.strftime(datetime.now(), "%Y-%m-%d %H:%M:%S"),
        },
        separators=(",", ":"),
        sort_keys=True,
        indent=2,
    )
    logger.info(service_info)
    WebhookSender.send_notification(
        "restart",
        f"<b>NITGEN SERVICE GATEWAY</b>\n\n<pre>{service_info}</pre>",
        dedup_key="service_restart",
    )


def start_threads():
    mdb_thread = threading.Thread(target=read_mdb_file, daemon=True, name="poller")
    mdb_thread.start()

    webhook_thread = threading.Thread(target=retry_send_webhook, daemon=True, name="retry")
    webhook_thread.start()

    heartbeat_thread = threading.Thread(
        target=heartbeat_loop, args=(stop_event,), daemon=True, name="heartbeat"
    )
    heartbeat_thread.start()

    return mdb_thread, webhook_thread, heartbeat_thread


def shutdown(threads, reason="unknown"):
    logger.info(f"Shutdown requested ({reason})")
    HealthMonitor.mark_stopping()
    stop_event.set()
    for t in threads:
        if t.is_alive():
            t.join(timeout=10)


SHUTDOWN_FLAG = os.path.join(app_data_dir(), "shutdown.flag")


def _consume_shutdown_flag() -> bool:
    """Bila installer menulis shutdown.flag, bersihkan dan minta stop."""
    try:
        if os.path.exists(SHUTDOWN_FLAG):
            try:
                os.remove(SHUTDOWN_FLAG)
            except Exception:
                logger.debug("Gagal hapus shutdown.flag", exc_info=True)
            logger.info("Shutdown flag terdeteksi dari installer; meminta stop.")
            return True
    except Exception:
        logger.debug("Cek shutdown.flag gagal", exc_info=True)
    return False


def _headless_loop():
    try:
        while not stop_event.is_set():
            if _consume_shutdown_flag():
                stop_event.set()
                break
            sleep(1)
    except KeyboardInterrupt:
        logger.info("Program stopped by user (CTRL + C).")
    except Exception:
        logger.exception("Unexpected error in main loop")


def _should_start_hidden() -> bool:
    args = {a.strip().lower() for a in sys.argv[1:]}
    if any(flag in args for flag in ("--show", "--visible", "/show", "/visible")):
        return False
    if any(flag in args for flag in ("--hidden", "--minimized", "/hidden", "/minimized")):
        return True
    # Default hidden saat startup/autostart (termasuk mode frozen / Windows startup)
    if getattr(sys, "frozen", False) or os.getenv("NITGEN_AUTOSTART") == "1":
        return True
    return True


def _run_gui():
    from src.gui import AppWindow
    from src.tray import create_tray_icon

    start_hidden = _should_start_hidden()
    window = AppWindow(
        on_quit=lambda: stop_event.set(),
        start_hidden=start_hidden,
        on_clear_log=clear_error_logs,
        shutdown_flag_path=SHUTDOWN_FLAG,
    )
    icon = create_tray_icon(
        on_exit=lambda: window.root.after(0, window.quit),
        on_show=lambda: window.root.after(0, window.show),
    )
    if icon is not None:
        threading.Thread(
            target=icon.run, daemon=True, name="tray"
        ).start()
        logger.info("Tray icon aktif.")
    try:
        window.run()
    finally:
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass


def main():
    # Health server start lebih dulu agar endpoint cepat tersedia;
    # notifikasi Telegram dikirim di background (bisa lambat/timeout).
    health = HealthServer()
    health.start()
    threading.Thread(
        target=log_service_info, daemon=True, name="service-info"
    ).start()
    threads = start_threads()

    disable_gui = os.getenv("NITGEN_NO_TRAY", "").lower() in ("1", "true", "yes")
    try:
        if disable_gui:
            _headless_loop()
        else:
            _run_gui()
    except Exception:
        logger.exception("GUI gagal, beralih ke mode headless")
        _headless_loop()
    finally:
        stop_event.set()
        shutdown(threads, reason="main-exit")
        health.stop()


if __name__ == "__main__":
    try:
        if not acquire_single_instance():
            sys.exit(0)
        DatabaseConnection.create_db()
        main()
    except KeyboardInterrupt:
        logger.info("Program stopped by user (CTRL + C).")
    except Exception:
        logger.exception("Unexpected error")
    finally:
        _release_single_instance()
        sys.exit(0)
