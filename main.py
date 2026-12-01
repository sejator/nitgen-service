import os
import sys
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
from src.config import POLL_INTERVAL, RETRY_INTERVAL
from src.fingerprint_handler import FingerprintHandler
from src.timestamp import TimestampManager
from src.health import HealthMonitor
from src.health_server import HealthServer
from src.heartbeat import heartbeat_loop
from src.paths import APP_NAME, app_data_dir

LOG_FILE = os.path.join(app_data_dir(), "error.log")
LOG_LEVEL = logging.ERROR
LOG_FORMAT = "%(asctime)s - %(levelname)s - %(message)s"

if LOG_FILE:
    try:
        handler = RotatingFileHandler(LOG_FILE, maxBytes=10**6, backupCount=3)
    except OSError:
        fallback_dir = os.path.join(os.getenv("LOCALAPPDATA") or os.path.expanduser("~"), slug)
        os.makedirs(fallback_dir, exist_ok=True)
        handler = RotatingFileHandler(os.path.join(fallback_dir, "error.log"), maxBytes=10**6, backupCount=3)
    logging.basicConfig(handlers=[handler], level=LOG_LEVEL, format=LOG_FORMAT)
else:
    logging.basicConfig(level=LOG_LEVEL, format=LOG_FORMAT)

logger = logging.getLogger(__name__)

stop_event = threading.Event()


def retry_send_webhook():
    while not stop_event.is_set():
        try:
            WebhookSender.retry_send_to_webhook()
        except Exception as e:
            logger.error(f"Error sending webhook: {e}")
            stop_event.wait(RETRY_INTERVAL)
            continue
        stop_event.wait(RETRY_INTERVAL)


def read_mdb_file():
    while not stop_event.is_set():
        HealthMonitor.poll_started()
        try:
            last_timestamp = TimestampManager.read_last_timestamp()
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


def _headless_loop():
    try:
        while not stop_event.is_set():
            sleep(1)
    except KeyboardInterrupt:
        logger.info("Program stopped by user (CTRL + C).")
    except Exception:
        logger.exception("Unexpected error in main loop")


def _run_gui():
    from src.gui import AppWindow
    from src.tray import create_tray_icon

    start_hidden = "--hidden" in sys.argv
    window = AppWindow(on_quit=lambda: stop_event.set(), start_hidden=start_hidden)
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
        DatabaseConnection.create_db()
        main()
    except KeyboardInterrupt:
        logger.info("Program stopped by user (CTRL + C).")
    except Exception:
        logger.exception("Unexpected error")
    finally:
        sys.exit(0)
