import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

from src.config import HEALTH_STALE_SECONDS, HEALTH_ERROR_THRESHOLD


@dataclass
class RuntimeState:
    started_at: float = field(default_factory=time.time)
    last_poll_started_at: Optional[float] = None
    last_poll_completed_at: Optional[float] = None
    last_poll_duration_ms: Optional[int] = None
    last_poll_status: Optional[str] = None
    last_poll_rows: int = 0
    last_row_at: Optional[float] = None
    last_error: Optional[str] = None
    last_error_at: Optional[float] = None
    consecutive_errors: int = 0
    total_polls: int = 0
    total_rows_processed: int = 0
    total_sent_ok: int = 0
    total_sent_fail: int = 0
    total_retries_sent: int = 0
    total_retries_failed: int = 0
    queue_depth: int = 0
    last_trace_id: Optional[str] = None
    stopping: bool = False


class HealthMonitor:
    _lock = threading.Lock()
    _state = RuntimeState()

    @classmethod
    def _now(cls) -> float:
        return time.time()

    @classmethod
    def snapshot(cls) -> dict:
        with cls._lock:
            s = cls._state
            now = cls._now()
            data = asdict(s)
            data["uptime_seconds"] = int(now - s.started_at) if s.started_at else 0
            if s.last_poll_completed_at:
                data["last_poll_age_seconds"] = int(now - s.last_poll_completed_at)
            else:
                data["last_poll_age_seconds"] = None
            if s.last_row_at:
                data["last_row_age_seconds"] = int(now - s.last_row_at)
            else:
                data["last_row_age_seconds"] = None
            if s.last_poll_started_at:
                data["last_poll_started_age_seconds"] = int(
                    now - s.last_poll_started_at
                )
            else:
                data["last_poll_started_age_seconds"] = None
            state = cls._classify(s, now)
            data["poller_state"] = state
            data["is_idle"] = state == "idle"
            return data

    @classmethod
    def _classify(cls, s: RuntimeState, now: float) -> str:
        """Klasifikasi status poller:
        - stopping : sedang shutdown
        - running  : poll sedang berlangsung
        - starting : belum pernah poll, masih dalam window startup
        - stuck    : poll tidak selesai / tidak dimulai melebihi stale threshold
        - idle     : poll sehat tapi belum ada data baru
        - ok       : poll sehat & baru saja memproses data
        """
        stale = HEALTH_STALE_SECONDS
        if s.stopping:
            return "stopping"
        in_flight = (
            s.last_poll_started_at is not None
            and (
                s.last_poll_completed_at is None
                or s.last_poll_started_at > s.last_poll_completed_at
            )
        )
        if in_flight:
            return "stuck" if (now - s.last_poll_started_at) > stale else "running"
        if s.last_poll_completed_at is None:
            uptime = now - s.started_at
            return "starting" if uptime <= stale else "stuck"
        if (now - s.last_poll_completed_at) > stale:
            return "stuck"
        # Error beruntun melewati ambang -> anggap macet, meski poll masih berjalan
        if s.consecutive_errors >= HEALTH_ERROR_THRESHOLD:
            return "stuck"
        if s.last_row_at is None or (now - s.last_row_at) > stale:
            return "idle"
        return "ok"

    @classmethod
    def poll_started(cls) -> None:
        with cls._lock:
            cls._state.last_poll_started_at = cls._now()
            cls._state.total_polls += 1

    @classmethod
    def poll_completed(
        cls, status: str, rows: int, duration_ms: int, error=None, trace_id=None
    ) -> None:
        with cls._lock:
            now = cls._now()
            s = cls._state
            s.last_trace_id = trace_id
            s.last_poll_completed_at = now
            s.last_poll_duration_ms = duration_ms
            s.last_poll_status = status
            s.last_poll_rows = rows
            s.total_rows_processed += rows
            if rows > 0:
                s.last_row_at = now
            if status == "error":
                s.consecutive_errors += 1
                s.last_error = error
                s.last_error_at = now
            else:
                s.consecutive_errors = 0

    @classmethod
    def record_sent(cls, ok: bool) -> None:
        with cls._lock:
            if ok:
                cls._state.total_sent_ok += 1
            else:
                cls._state.total_sent_fail += 1

    @classmethod
    def record_retry_sent(cls) -> None:
        with cls._lock:
            cls._state.total_retries_sent += 1

    @classmethod
    def record_retry_failed(cls) -> None:
        with cls._lock:
            cls._state.total_retries_failed += 1

    @classmethod
    def set_queue_depth(cls, depth: int) -> None:
        with cls._lock:
            cls._state.queue_depth = depth

    @classmethod
    def mark_stopping(cls) -> None:
        with cls._lock:
            cls._state.stopping = True
