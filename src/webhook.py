import hmac
import hashlib
import html
import json
import logging
import random
import threading
import time
import requests
from datetime import datetime, timedelta
from src.database import DatabaseConnection
from src.timestamp import TimestampManager
from src.health import HealthMonitor
from src.config import (
    WEBHOOK_URLS,
    SECRET_KEY,
    TELEGRAM_TOKEN,
    TELEGRAM_CHAT_ID,
    MAX_RETRY,
    NOTIFY_RESTART,
    NOTIFY_ATTENDANCE,
    NOTIFY_WEBHOOK_ERROR,
    NOTIFY_COOLDOWN_SECONDS,
    BACKOFF_BASE,
    BACKOFF_MAX,
)

BASE_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Adms Server Nitgen/1.0(Nitgen Service Gateway)",
    "Accept": "application/json",
}

logger = logging.getLogger(__name__)


_CATEGORY_FLAGS = {"restart": NOTIFY_RESTART, "attendance": NOTIFY_ATTENDANCE, "webhook_error": NOTIFY_WEBHOOK_ERROR}
_SPAM_LOCK = threading.Lock()
_SPAM_STATE = {}

def _should_send_notification(category: str, dedup_key: str | None = None, cooldown_sec: int | None = None) -> tuple[bool, int]:
    if not _CATEGORY_FLAGS.get(category, False):
        return False, 0
    cd = NOTIFY_COOLDOWN_SECONDS if cooldown_sec is None else max(0, int(cooldown_sec))
    if cd <= 0 or not dedup_key:
        return True, 0
    now = time.monotonic()
    key = f"{category}:{dedup_key}"
    with _SPAM_LOCK:
        st = _SPAM_STATE.get(key)
        if st is None:
            _SPAM_STATE[key] = {"last_sent": now, "suppressed": 0}
            return True, 0
        if now - st["last_sent"] < cd:
            st["suppressed"] = int(st.get("suppressed", 0)) + 1
            return False, 0
        sup = int(st.get("suppressed", 0))
        st["last_sent"] = now
        st["suppressed"] = 0
        return True, sup

def _build_headers(signature: str, trace_id: str | None = None) -> dict:
    headers = dict(BASE_HEADERS)
    headers["X-Adms-Signature"] = signature
    if trace_id:
        headers["X-Trace-Id"] = trace_id
    return headers


def _escape_html(val: object) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _format_error_message(url: str, trace_id: str | None, err: object) -> str:
    safe_url = _escape_html(url or "-")
    safe_trace = _escape_html(trace_id or "-")
    safe_err = _escape_html(str(err or "").strip())
    return (
        "<b>ERROR WEBHOOK NITGEN</b>\n"
        f"URL: <code>{safe_url}</code>\n"
        f"Trace: <code>{safe_trace}</code>\n"
        f"Error: <code>{safe_err}</code>"
    )


def _format_payload_message(title: str, payload: object) -> str:
    safe_title = _escape_html(title)
    safe_payload = _escape_html(payload)
    return f"<b>{safe_title}</b>\n\n<pre>{safe_payload}</pre>"


class WebhookSender:
    @staticmethod
    def send_notification(category: str, message: str, dedup_key: str | None = None, cooldown_sec: int | None = None) -> bool:
        allowed, suppressed = _should_send_notification(category, dedup_key=dedup_key, cooldown_sec=cooldown_sec)
        if not allowed:
            return False
        final_msg = str(message or "")
        if suppressed > 0:
            cd_val = NOTIFY_COOLDOWN_SECONDS if cooldown_sec is None else max(0, int(cooldown_sec))
            final_msg = f"{final_msg}\n<i>(+{suppressed} kejadian serupa dalam {cd_val}s terakhir)</i>"
        WebhookSender.send_to_telegram(final_msg)
        return True

    @staticmethod
    def send_to_telegram(message):
        if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
            logger.warning('Telegram dilewati: token atau chat id kosong')
            return
        url = 'https://api.telegram.org/bot' + TELEGRAM_TOKEN + '/sendMessage'
        text = str(message or '')
        if len(text) > 3900:
            text = text[:3900] + ' ... (pesan dipotong)'
        base = dict(chat_id=TELEGRAM_CHAT_ID, text=text)
        base['disable_web_page_preview'] = True
        attempts = [dict(base, parse_mode='HTML'), dict(base)]
        last = 'unknown'
        for i, data in enumerate(attempts):
            try:
                resp = requests.post(url, data=data, timeout=30)
            except requests.exceptions.RequestException as e:
                last = str(e)
                break
            if resp.status_code == 200:
                return
            try:
                desc = str(resp.json().get('description') or '')
            except Exception:
                desc = (resp.text or '')[:200]
            last = str(resp.status_code) + ' ' + desc
            if resp.status_code == 400 and 'parse' in desc.lower() and i == 0:
                continue
            break
        logger.error('Gagal mengirim data ke Telegram: ' + last)

    @staticmethod
    def send_to_webhook(payload, latest_timestamp, trace_id=None):
        signature = hmac.new(
            SECRET_KEY.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()

        for url in WEBHOOK_URLS:
            headers = _build_headers(signature, trace_id)
            try:
                response = requests.post(url, data=payload, headers=headers, timeout=30)
                response.raise_for_status()
                HealthMonitor.record_sent(True)
                logger.info(f"Data berhasil di kirim ke {url}")

                WebhookSender.send_notification(
                    "attendance",
                    _format_payload_message("WEBHOOK NITGEN", payload),
                    dedup_key="attendance_sent",
                    cooldown_sec=min(NOTIFY_COOLDOWN_SECONDS, 10),
                )
            except requests.exceptions.RequestException as e:
                HealthMonitor.record_sent(False)
                logger.error(
                    f"[trace={trace_id}] Gagal mengirim data ke {url}: {e}"
                )
                WebhookSender.save_to_database(payload, signature, url, trace_id)
                WebhookSender.send_notification(
                    "webhook_error",
                    _format_error_message(url, trace_id, e),
                    dedup_key=f"send:{url}:{type(e).__name__}",
                )

        TimestampManager.write_last_timestamp(latest_timestamp)
        logger.info(f"Timestamp terakhir disimpan: {latest_timestamp}")

    @staticmethod
    def send_payload(payload: str, trace_id: str | None = None) -> bool:
        """Kirim payload ke semua webhook TANPA mengubah watermark timestamp.

        Dipakai untuk kirim ulang manual dari tab Query (data MDB).
        Payload yang gagal otomatis masuk ke antrean SQLite untuk retry
        berikutnya. Return True bila semua URL berhasil.
        """
        signature = hmac.new(
            SECRET_KEY.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        if not WEBHOOK_URLS:
            for url in ("",):
                err_msg = "WEBHOOK_URLS kosong"
                WebhookSender.save_to_database(payload, signature, url, trace_id)
                WebhookSender.send_notification(
                    "webhook_error",
                    _format_error_message(url, trace_id, err_msg),
                    dedup_key=f"send:{url}:EmptyWebhookURLs",
                )
            return False
        all_ok = True
        for url in WEBHOOK_URLS:
            headers = _build_headers(signature, trace_id)
            try:
                response = requests.post(
                    url, data=payload, headers=headers, timeout=30
                )
                response.raise_for_status()  # gagal -> masuk antrean retry SQLite, tidak dihapus
                HealthMonitor.record_sent(True)
                logger.info(f"Payload berhasil dikirim ke {url}")

                WebhookSender.send_notification(
                    "attendance",
                    _format_payload_message("RESEND MANUAL NITGEN", payload),
                    dedup_key="attendance_resend",
                    cooldown_sec=min(NOTIFY_COOLDOWN_SECONDS, 10),
                )
            except requests.exceptions.RequestException as e:
                HealthMonitor.record_sent(False)
                all_ok = False
                logger.error(
                    f"[trace={trace_id}] Gagal mengirim payload ke {url}: {e}"
                )
                WebhookSender.save_to_database(payload, signature, url, trace_id)
                WebhookSender.send_notification(
                    "webhook_error",
                    _format_error_message(url, trace_id, e),
                    dedup_key=f"send:{url}:{type(e).__name__}",
                )
        return all_ok

    @staticmethod
    def save_to_database(payload, signature, webhook_url, trace_id=None):
        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            pin = ""
            event_time = timestamp
            try:
                data = json.loads(payload)
                pin = str(data.get("pin", "") or "")
                event_time = str(data.get("waktu") or timestamp)
            except Exception:
                pass
            conn = DatabaseConnection.get_sqlite_connection()
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO logs (payload, signature, webhook_url, timestamp, "
                "retry_count, trace_id, pin, event_time) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (payload, signature, webhook_url, timestamp, 0, trace_id, pin, event_time),
            )
            conn.commit()
            conn.close()
            logger.info("Data webhook yang gagal disimpan ke SQLite.")
        except Exception as e:
            logger.error(f"Error menyimpan data gagal ke SQLite: {e}")

    @staticmethod
    def resend_by_id(log_id: int) -> bool:
        """Kirim ulang satu log antrean berdasarkan id.

        Return True jika berhasil (baris dihapus), False jika gagal
        (retry_count naik dan next_attempt_at diperbarui).
        """
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cur = conn.cursor()
            cur.execute(
                "SELECT payload, signature, webhook_url, trace_id, retry_count "
                "FROM logs WHERE id = ?",
                (log_id,),
            )
            row = cur.fetchone()
            if not row:
                return False
            payload, signature, webhook_url, trace_id, retry_count = row
            headers = _build_headers(signature, trace_id)
            try:
                response = requests.post(
                    webhook_url, data=payload, headers=headers, timeout=30
                )
                response.raise_for_status()
                HealthMonitor.record_retry_sent()
                cur.execute("DELETE FROM logs WHERE id = ?", (log_id,))
                conn.commit()
                logger.info(f"Resend id={log_id} OK ke {webhook_url}")
                return True
            except requests.exceptions.RequestException as e:
                HealthMonitor.record_retry_failed()
                new_retry = int(retry_count or 0) + 1
                base = min(
                    BACKOFF_MAX, BACKOFF_BASE * (2 ** (new_retry - 1))
                )
                delay = max(1, int(base * random.uniform(0.8, 1.2)))
                next_at = (
                    datetime.now() + timedelta(seconds=delay)
                ).strftime("%Y-%m-%d %H:%M:%S")
                cur.execute(
                    "UPDATE logs SET retry_count = ?, next_attempt_at = ? "
                    "WHERE id = ?",
                    (new_retry, next_at, log_id),
                )
                conn.commit()
                logger.warning(
                    f"Resend id={log_id} gagal: {e} (retry={new_retry}, next={next_at})"
                )
                return False
        except Exception as e:
            logger.error(f"resend_by_id({log_id}) error: {e}")
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    @staticmethod
    def retry_send_to_webhook():
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cursor = conn.cursor()

            cursor.execute(
                "SELECT COUNT(*) FROM logs WHERE retry_count < ?",
                (int(MAX_RETRY),),
            )
            HealthMonitor.set_queue_depth(int(cursor.fetchone()[0]))

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                "SELECT id, payload, signature, webhook_url, retry_count, trace_id "
                "FROM logs "
                "WHERE retry_count < ? "
                "  AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
                "ORDER BY id ASC LIMIT 30",
                (int(MAX_RETRY), now_str),
            )
            rows = cursor.fetchall()

            if not rows:
                return None

            for row in rows:
                id, payload, signature, webhook_url, retry_count, trace_id = row
                headers = _build_headers(signature, trace_id)
                try:
                    response = requests.post(
                        webhook_url,
                        data=payload,
                        headers=headers,
                        timeout=30,
                    )
                    response.raise_for_status()
                    HealthMonitor.record_retry_sent()
                    logger.info(f"Data berhasil dikirim ulang ke {webhook_url}")

                    # Jika pengiriman berhasil, hapus dari tabel logs
                    cursor.execute("DELETE FROM logs WHERE id = ?", (id,))
                    conn.commit()

                    WebhookSender.send_notification(
                        "attendance",
                        _format_payload_message("RETRY WEBHOOK NITGEN", payload),
                        dedup_key="attendance_retry",
                        cooldown_sec=min(NOTIFY_COOLDOWN_SECONDS, 10),
                    )

                except requests.exceptions.RequestException as e:
                    HealthMonitor.record_retry_failed()
                    new_retry = retry_count + 1
                    base_delay = min(
                        BACKOFF_MAX,
                        BACKOFF_BASE * (2 ** (new_retry - 1)),
                    )
                    delay = max(1, int(base_delay * random.uniform(0.8, 1.2)))
                    next_at = (
                        datetime.now() + timedelta(seconds=delay)
                    ).strftime("%Y-%m-%d %H:%M:%S")
                    logger.warning(
                        f"Kirim ulang gagal ID {id} ke {webhook_url}: {e} "
                        f"(retry={new_retry}, next in {delay}s)"
                    )
                    cursor.execute(
                        "UPDATE logs SET retry_count = ?, "
                        "next_attempt_at = ? WHERE id = ?",
                        (new_retry, next_at, id),
                    )
                    conn.commit()
        except Exception as e:
            logger.error(f"Gagal mengirim ulang ke webhook: {e}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.debug("Gagal menutup koneksi SQLite retry", exc_info=True)
