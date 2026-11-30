"""Heartbeat Telegram periodik berbasis HealthMonitor.

Mengirim ringkasan kondisi service ke Telegram setiap HEARTBEAT_INTERVAL
detik agar operator tahu service hidup meski tidak ada aktivitas.
"""

import logging
import threading
from datetime import datetime

from src.config import HEARTBEAT_INTERVAL
from src.health import HealthMonitor
from src.webhook import WebhookSender

logger = logging.getLogger(__name__)


def _fmt_age(seconds) -> str:
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def build_heartbeat_message() -> str:
    s = HealthMonitor.snapshot()
    lines = [
        "<b>NITGEN HEARTBEAT</b>",
        "",
        f"State: <b>{s.get('poller_state', '?')}</b>",
        f"Uptime: {_fmt_age(s.get('uptime_seconds'))}",
        f"Poll terakhir: {_fmt_age(s.get('last_poll_age_seconds'))} lalu "
        f"(status={s.get('last_poll_status') or '-'}, "
        f"rows={s.get('last_poll_rows', 0)}, "
        f"{s.get('last_poll_duration_ms') or 0}ms)",
        f"Data terakhir: {_fmt_age(s.get('last_row_age_seconds'))} lalu",
        f"Total poll: {s.get('total_polls', 0)} "
        f"(rows={s.get('total_rows_processed', 0)})",
        f"Kirim OK/Gagal: {s.get('total_sent_ok', 0)}/{s.get('total_sent_fail', 0)}",
        f"Retry OK/Gagal: {s.get('total_retries_sent', 0)}/"
        f"{s.get('total_retries_failed', 0)}",
        f"Antrean retry: {s.get('queue_depth', 0)}",
        f"Error beruntun: {s.get('consecutive_errors', 0)}",
    ]
    if s.get("last_error"):
        lines.append(f"Error terakhir: <code>{s['last_error']}</code>")
    if s.get("last_trace_id"):
        lines.append(f"Trace terakhir: <code>{s['last_trace_id']}</code>")
    lines.append(
        f"<i>{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</i>"
    )
    return "\n".join(lines)


def send_heartbeat_once() -> None:
    try:
        WebhookSender.send_to_telegram(build_heartbeat_message())
        logger.info("Heartbeat Telegram terkirim.")
    except Exception:
        logger.exception("Gagal mengirim heartbeat Telegram")


def heartbeat_loop(stop_event: threading.Event) -> None:
    if HEARTBEAT_INTERVAL <= 0:
        logger.info("Heartbeat dinonaktifkan (HEARTBEAT_INTERVAL=0).")
        return
    logger.info(f"Heartbeat aktif tiap {HEARTBEAT_INTERVAL} detik.")
    while not stop_event.is_set():
        if stop_event.wait(HEARTBEAT_INTERVAL):
            break
        send_heartbeat_once()
