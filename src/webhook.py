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
    WEBHOOK_MODE,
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
# Lock global agar proses kirim ulang (manual/GUI) dan retry background
# tidak mengirim baris yang sama secara bersamaan (penyebab data dobel).
_RESEND_LOCK = threading.RLock()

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

def build_idempotency_key(
    payload: str, webhook_url: str = "", logindex: object = None
) -> str:
    """Bentuk kunci idempotency deterministik tanpa mengubah format payload."""
    payload_str = str(payload or "")
    url_str = str(webhook_url or "")
    payload_digest = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
    url_digest = hashlib.sha256(url_str.encode("utf-8")).hexdigest()[:12]
    log_idx_str = str(logindex).strip() if logindex is not None and str(logindex).strip() != "" else ""
    if log_idx_str:
        return f"log:{log_idx_str}:{payload_digest[:16]}:{url_digest}"
    return f"evt:{payload_digest}:{url_digest}"


def _build_headers(
    signature: str,
    trace_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    headers = dict(BASE_HEADERS)
    headers["X-Adms-Signature"] = signature
    if trace_id:
        headers["X-Trace-Id"] = trace_id
    if idempotency_key:
        headers["X-Idempotency-Key"] = idempotency_key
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
    def send_to_webhook(payload, latest_timestamp, trace_id=None, logindex=None):
        signature = hmac.new(
            SECRET_KEY.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        _dispatch_payload(
            payload,
            signature,
            trace_id,
            logindex,
            notify_title="WEBHOOK NITGEN",
            notify_dedup="attendance_sent",
        )
        logger.info(f"Batch webhook selesai diproses untuk timestamp: {latest_timestamp}")

    @staticmethod
    def send_payload(payload: str, trace_id: str | None = None, logindex: object = None) -> bool:
        """Kirim payload ke semua webhook TANPA mengubah watermark timestamp.

        Dipakai untuk kirim ulang manual dari tab Query (data MDB).
        Payload yang gagal otomatis masuk ke antrean SQLite untuk retry
        berikutnya. Return True bila semua URL berhasil.
        """
        signature = hmac.new(
            SECRET_KEY.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        return _dispatch_payload(
            payload,
            signature,
            trace_id,
            logindex,
            notify_title="RESEND MANUAL NITGEN",
            notify_dedup="attendance_resend",
            force=True,
        )

    @staticmethod
    def save_to_database(payload, signature, webhook_url, trace_id=None, idempotency_key=None):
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
            idem_key = idempotency_key or build_idempotency_key(payload, webhook_url=webhook_url)
            conn = DatabaseConnection.get_sqlite_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id FROM logs WHERE idempotency_key = ? AND retry_count < ? LIMIT 1",
                    (idem_key, int(MAX_RETRY)),
                )
                if cursor.fetchone() is not None:
                    logger.info(
                        f"Lewati simpan duplikat ke SQLite (idempotency_key={idem_key})."
                    )
                    return
                cursor.execute(
                    "INSERT INTO logs (payload, signature, webhook_url, timestamp, "
                    "retry_count, trace_id, pin, event_time, idempotency_key) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (payload, signature, webhook_url, timestamp, 0, trace_id, pin, event_time, idem_key),
                )
                conn.commit()
                logger.info("Data webhook yang gagal disimpan ke SQLite.")
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"Error menyimpan data gagal ke SQLite: {e}")

    @staticmethod
    def is_idempotency_key_pending(idempotency_key: str) -> bool:
        """Cek apakah idempotency_key sudah ada di antrean SQLite dengan status pending."""
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cur = conn.cursor()
            cur.execute(
                "SELECT id FROM logs WHERE idempotency_key = ? AND retry_count < ? LIMIT 1",
                (idempotency_key, int(MAX_RETRY)),
            )
            return cur.fetchone() is not None
        except Exception as e:
            logger.debug(f"is_idempotency_key_pending cek gagal: {e}")
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    @staticmethod
    def get_all_pending_logs() -> list:
        """Ambil SEMUA log antrean (pending + dead-letter) untuk kirim ulang semua."""
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cur = conn.cursor()
            cur.execute(
                "SELECT id, payload, signature, webhook_url, retry_count, trace_id, idempotency_key "
                "FROM logs ORDER BY id ASC"
            )
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        except Exception as e:
            logger.error(f"get_all_pending_logs error: {e}")
            return []
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    @staticmethod
    def resend_all_pending(
        batch_size: int = 100,
        per_item_delay: float = 0.2,
        progress_cb=None,
    ) -> dict:
        """Kirim ulang SEMUA log antrean yang pending (tanpa batas 500).

        Return dict statistik {ok, fail, skipped, total}.
        Setiap item diberi jeda singkat dan tiap batch jeda lebih agar
        tidak membebani server tujuan.
        """
        stats = {"ok": 0, "fail": 0, "skipped": 0, "total": 0}
        logs = WebhookSender.get_all_pending_logs()
        stats["total"] = len(logs)
        if not logs:
            return stats
        # Urutkan id DESC: duplikat (id lebih besar) dihapus lebih dulu
        # sebelum baris kanonik (id lebih kecil) dikirim.
        logs = sorted(logs, key=lambda x: -int(x.get("id") or 0))
        for i, item in enumerate(logs):
            log_id = int(item["id"])
            try:
                ok = WebhookSender.resend_by_id(log_id)
            except Exception as e:
                logger.exception(f"resend_all_pending id={log_id} error: {e}")
                ok = False
            if ok:
                stats["ok"] += 1
            else:
                # Bedakan gagal (baris masih ada) vs dilewati (baris dihapus = duplikat).
                still = True
                conn = None
                try:
                    conn = DatabaseConnection.get_sqlite_connection()
                    c2 = conn.cursor()
                    c2.execute("SELECT 1 FROM logs WHERE id = ?", (log_id,))
                    still = c2.fetchone() is not None
                except Exception:
                    still = True
                finally:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
                if still:
                    stats["fail"] += 1
                else:
                    stats["skipped"] += 1
            if progress_cb is not None:
                try:
                    progress_cb(i + 1, stats["total"], dict(stats))
                except Exception:
                    pass
            if per_item_delay > 0:
                time.sleep(per_item_delay)
            if (i + 1) % batch_size == 0 and (i + 1) < stats["total"]:
                time.sleep(0.5)
        return stats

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
                "SELECT payload, signature, webhook_url, trace_id, retry_count, idempotency_key "
                "FROM logs WHERE id = ?",
                (log_id,),
            )
            row = cur.fetchone()
            if not row:
                return False
            payload, signature, webhook_url, trace_id, retry_count, idempotency_key = row
            idem_key = idempotency_key or build_idempotency_key(payload, webhook_url=webhook_url)
            # Dedup anti-deadlock: bila ada baris pending lain dengan idempotency_key
            # sama dan id LEBIH KECIL, baris ini adalah duplikat -> hapus tanpa kirim.
            # Baris kanonik (id terkecil) tetap diproses sehingga selalu ada yang
            # terkirim (sebelumnya saling-skip sehingga tak pernah terkirim).
            cur.execute(
                "SELECT id FROM logs WHERE idempotency_key = ? AND id < ? LIMIT 1",
                (idem_key, log_id),
            )
            dup = cur.fetchone()
            if dup is not None:
                cur.execute("DELETE FROM logs WHERE id = ?", (log_id,))
                conn.commit()
                logger.info(
                    f"Resend id={log_id} dilewati (duplikat; baris kanonik id={dup[0]})."
                )
                return False
            headers = _build_headers(signature, trace_id, idempotency_key=idem_key)
            try:
                # Serialisasi pengiriman agar tidak balapan dengan retry background.
                with _RESEND_LOCK:
                    response = requests.post(
                        webhook_url, data=payload, headers=headers, timeout=30
                    )
                    response.raise_for_status()
                    HealthMonitor.record_retry_sent()
                cur.execute("DELETE FROM logs WHERE id = ?", (log_id,))
                # Bersihkan SEMUA sisa duplikat idempotency_key (pending maupun
                # dead-letter) agar tidak terkirim ulang/dobel.
                cur.execute(
                    "DELETE FROM logs WHERE idempotency_key = ?",
                    (idem_key,),
                )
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
                "SELECT id, payload, signature, webhook_url, retry_count, trace_id, idempotency_key "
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
                id, payload, signature, webhook_url, retry_count, trace_id, idempotency_key = row
                idem_key = idempotency_key or build_idempotency_key(payload, webhook_url=webhook_url)
                headers = _build_headers(signature, trace_id, idempotency_key=idem_key)
                try:
                    # Cek ulang: baris bisa saja sudah dihapus proses resend manual.
                    cursor.execute("SELECT 1 FROM logs WHERE id = ?", (id,))
                    if cursor.fetchone() is None:
                        continue
                    # Serialisasi agar tidak balapan dengan resend manual (dobel kirim).
                    with _RESEND_LOCK:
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
                    cursor.execute(
                        "DELETE FROM logs WHERE idempotency_key = ?",
                        (idem_key,),
                    )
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

    @staticmethod
    def get_dead_letter_items(limit: int = 100) -> list:
        """Ambil item antrean yang mentok di MAX_RETRY (terbaru dulu)."""
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cur = conn.cursor()
            cur.execute(
                "SELECT id, pin, event_time, webhook_url, retry_count, trace_id, "
                "idempotency_key, timestamp FROM logs WHERE retry_count >= ? "
                "ORDER BY id DESC LIMIT ?",
                (int(MAX_RETRY), int(limit)),
            )
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        except Exception as e:
            logger.error(f"get_dead_letter_items error: {e}")
            return []
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    @staticmethod
    def get_dead_letter_count() -> int:
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM logs WHERE retry_count >= ?", (int(MAX_RETRY),))
            row = cur.fetchone()
            return int(row[0]) if row else 0
        except Exception as e:
            logger.error(f"get_dead_letter_count error: {e}")
            return 0
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    @staticmethod
    def reset_dead_letter(log_id=None) -> int:
        """Reset retry_count=0 & next_attempt_at=NULL agar diproses ulang."""
        conn = None
        try:
            conn = DatabaseConnection.get_sqlite_connection()
            cur = conn.cursor()
            if log_id is not None:
                cur.execute(
                    "UPDATE logs SET retry_count = 0, next_attempt_at = NULL "
                    "WHERE id = ? AND retry_count >= ?",
                    (int(log_id), int(MAX_RETRY)),
                )
            else:
                cur.execute(
                    "UPDATE logs SET retry_count = 0, next_attempt_at = NULL "
                    "WHERE retry_count >= ?",
                    (int(MAX_RETRY),),
                )
            conn.commit()
            n = int(cur.rowcount or 0)
            logger.info(f"Reset dead-letter: {n} item dikembalikan ke antrean.")
            return n
        except Exception as e:
            logger.error(f"reset_dead_letter error: {e}")
            return 0
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def mask_secret(val) -> str:
    """Samarkan nilai rahasia: hanya 4 karakter terakhir yang tampak."""
    s = str(val or "").strip()
    if not s:
        return ""
    if len(s) <= 4:
        return "*" * len(s)
    return ("*" * (len(s) - 4)) + s[-4:]


def _webhook_mode() -> str:
    mode = str(WEBHOOK_MODE or "all").strip().lower()
    return mode if mode in ("all", "failover") else "all"


def _payload_event_time(payload):
    try:
        data = json.loads(payload)
        wt = data.get("waktu")
        return str(wt) if wt else None
    except Exception:
        return None


def _dispatch_payload(payload, signature, trace_id=None, logindex=None,
                      notify_title=None, notify_dedup=None, force=False) -> bool:
    """Kirim payload ke webhook sesuai WEBHOOK_MODE dengan watermark per-URL.

    mode=all      : kirim ke semua URL (perilaku lama).
    mode=failover : coba URL berurutan; berhenti di URL pertama yang sukses.

    Tiap URL punya watermark sendiri: URL yang sudah menerima event ini
    (watermark >= waktu event) dilewati agar tidak dobel ke URL yang sama.

    force=True  : abaikan cek watermark (kirim ulang manual dari tab Query).
                  Watermark TIDAK diperbarui agar posisi poller tidak mundur.
    """
    mode = _webhook_mode()
    urls = list(WEBHOOK_URLS)
    if not urls:
        err_msg = "WEBHOOK_URLS kosong"
        logger.error(f"[trace={trace_id}] {err_msg}")
        WebhookSender.send_notification(
            "webhook_error",
            _format_error_message("", trace_id, err_msg),
            dedup_key="send::EmptyWebhookURLs",
        )
        return False

    event_time = _payload_event_time(payload)
    watermarks = TimestampManager.read_per_url(urls)

    all_ok = True
    for url in urls:
        if not force and event_time:
            wm = watermarks.get(url)
            if wm and str(wm) >= event_time:
                logger.debug(f"[trace={trace_id}] Lewati {url}: watermark {wm} >= {event_time}")
                continue
        idem_key = build_idempotency_key(payload, webhook_url=url, logindex=logindex)
        headers = _build_headers(signature, trace_id, idempotency_key=idem_key)
        try:
            response = requests.post(url, data=payload, headers=headers, timeout=30)
            response.raise_for_status()
            HealthMonitor.record_sent(True)
            logger.info(f"Data berhasil dikirim ke {url}")
            if event_time and not force:
                TimestampManager.write_per_url(url, event_time)
            if notify_title:
                WebhookSender.send_notification(
                    "attendance",
                    _format_payload_message(notify_title, payload),
                    dedup_key=notify_dedup or "attendance_sent",
                    cooldown_sec=min(NOTIFY_COOLDOWN_SECONDS, 10),
                )
            if mode == "failover":
                return True
        except requests.exceptions.RequestException as e:
            HealthMonitor.record_sent(False)
            all_ok = False
            logger.error(f"[trace={trace_id}] Gagal mengirim data ke {url}: {e}")
            WebhookSender.save_to_database(
                payload, signature, url, trace_id, idempotency_key=idem_key
            )
            WebhookSender.send_notification(
                "webhook_error",
                _format_error_message(url, trace_id, e),
                dedup_key=f"send:{url}:{type(e).__name__}",
            )
    if mode == "failover":
        return False
    return all_ok


def run_self_test() -> dict:
    """Uji cepat koneksi MDB/ODBC dan keterjangkauan URL webhook."""
    results = {"odbc": False, "webhooks": [], "webhook_mode": _webhook_mode()}
    try:
        # Jet/ACE menolak 'SELECT 1' tanpa FROM, jadi validasi pakai tabel inti.
        with DatabaseConnection.odbc_cursor() as cur:
            cur.execute("SELECT TOP 1 logindex FROM NGAC_LOG")
            cur.fetchone()
        results["odbc"] = True
    except Exception as exc:
        results["odbc_error"] = f"{type(exc).__name__}: {exc}"

    for url in WEBHOOK_URLS:
        item = {"url": url, "ok": False}
        try:
            resp = requests.head(url, timeout=5, allow_redirects=True)
            if resp.status_code in (405, 501):
                resp = requests.get(url, timeout=5, allow_redirects=True)
            item["status"] = resp.status_code
            item["ok"] = resp.status_code < 500
        except Exception as exc:
            item["error"] = f"{type(exc).__name__}: {exc}"
        results["webhooks"].append(item)
    return results
