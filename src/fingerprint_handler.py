import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from src.database import DatabaseConnection
from src.timestamp import TimestampManager
from src.webhook import WebhookSender

logger = logging.getLogger(__name__)


def _strip_pin(userid) -> str:
    s = str(userid or "").strip()
    return s[:-5] if len(s) > 5 else s


@dataclass
class PollResult:
    """Hasil satu siklus polling MDB."""
    status: str
    rows_processed: int
    last_timestamp: Optional[datetime]
    error: Optional[str]
    duration_ms: int
    trace_id: Optional[str] = None


class FingerprintHandler:
    @staticmethod
    def _build_query() -> str:
        return """
            SELECT TOP 30 l.nodeid AS key, l.userid AS pin, l.logtime AS waktu, l.authresult AS status,
            l.authtype AS verifikasi, l.functionno AS workcode, l.logindex, l.slogtime 
            FROM NGAC_LOG l
            WHERE l.authresult = 0 AND l.slogtime > ? 
            ORDER BY l.slogtime ASC
        """

    @staticmethod
    def _row_to_payload(row) -> str:
        fingerprint_data = {
            "key": row.key,
            "pin": _strip_pin(row.pin),
            "waktu": row.waktu.strftime("%Y-%m-%d %H:%M:%S"),
            "status": row.status,
            "verifikasi": row.verifikasi,
            "workcode": int(row.workcode),
        }
        return json.dumps(fingerprint_data, separators=(",", ":"), sort_keys=True)

    @staticmethod
    def find_pooling(last_checked_time: datetime) -> PollResult:
        """Ambil data baru dari MDB dan kirim ke webhook.

        Selalu mengembalikan PollResult (tidak melempar exception ke pemanggil)
        agar loop utama dapat membedakan status 'empty', 'ok', dan 'error'
        untuk kebutuhan deteksi idle/heartbeat.
        """
        trace_id = uuid.uuid4().hex[:12]
        started = time.perf_counter()
        conn = None
        try:
            conn = DatabaseConnection.get_odbc_connection()
            cursor = conn.cursor()

            query = FingerprintHandler._build_query()
            logger.info(
                f"[trace={trace_id}] Mengambil data setelah waktu: {last_checked_time}"
            )
            cursor.execute(query, (last_checked_time,))
            rows = cursor.fetchall()

            duration_ms = int((time.perf_counter() - started) * 1000)
            if not rows:
                logger.info(f"[trace={trace_id}] Tidak ada data baru.")
                return PollResult(
                    "empty", 0, None, None, duration_ms, trace_id=trace_id
                )

            latest_timestamp = rows[-1].slogtime
            for row in rows:
                payload = FingerprintHandler._row_to_payload(row)
                logindex = getattr(row, "logindex", None)
                WebhookSender.send_to_webhook(
                    payload, latest_timestamp, trace_id, logindex=logindex
                )

            TimestampManager.write_last_timestamp(latest_timestamp)
            logger.info(f"[trace={trace_id}] Timestamp terakhir disimpan: {latest_timestamp}")

            return PollResult(
                "ok",
                len(rows),
                latest_timestamp,
                None,
                int((time.perf_counter() - started) * 1000),
                trace_id=trace_id,
            )
        except Exception as e:
            logger.exception(f"[trace={trace_id}] Gagal polling MDB")
            return PollResult(
                "error",
                0,
                None,
                f"{type(e).__name__}: {e}",
                int((time.perf_counter() - started) * 1000),
                trace_id=trace_id,
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.debug("Gagal menutup koneksi ODBC", exc_info=True)
