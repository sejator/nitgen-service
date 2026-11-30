import hmac
import hashlib
import json
import logging
import random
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
    DEBUG,
    BACKOFF_BASE,
    BACKOFF_MAX,
)

BASE_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Adms Server Nitgen/1.0(Nitgen Service Gateway)",
    "Accept": "application/json",
}

logger = logging.getLogger(__name__)


def _build_headers(signature: str, trace_id: str | None = None) -> dict:
    headers = dict(BASE_HEADERS)
    headers["X-Adms-Signature"] = signature
    if trace_id:
        headers["X-Trace-Id"] = trace_id
    return headers


class WebhookSender:
    @staticmethod
    def send_to_telegram(message):
        telegram_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "html",
        }
        try:
            response = requests.post(telegram_url, data=payload, timeout=30)
            response.raise_for_status()
        except requests.exceptions.RequestException as e:
            logger.error(f"Gagal mengirim data ke Telegram: {e}")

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

                if DEBUG:
                    WebhookSender.send_to_telegram(
                        f"<b>WEBHOOK NITGEN</b>\n\n<pre>{payload}</pre>"
                    )
            except requests.exceptions.RequestException as e:
                HealthMonitor.record_sent(False)
                logger.error(
                    f"[trace={trace_id}] Gagal mengirim data ke {url}: {e}"
                )
                WebhookSender.save_to_database(payload, signature, url, trace_id)

        TimestampManager.write_last_timestamp(latest_timestamp)
        logger.info(f"Timestamp terakhir disimpan: {latest_timestamp}")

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

                    if DEBUG:
                        WebhookSender.send_to_telegram(
                            f"<b>RETRY WEBHOOK NITGEN</b>\n\n<pre>{payload}</pre>"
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
