"""HTTP health endpoint untuk Nitgen Service.

Endpoint:
  GET /health   -> 200 jika poll terakhir masih fresh & service tidak stopping,
                   503 jika sebaliknya.
  GET /ready    -> 200 selalu (service siap).
  GET /metrics  -> 200, format Prometheus text (default);
                   tambahkan ?format=json untuk snapshot mentah.
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.config import HEALTH_HOST, HEALTH_PORT, HEALTH_STALE_SECONDS
from src.health import HealthMonitor

logger = logging.getLogger(__name__)


def _is_healthy(snapshot: dict) -> bool:
    """Sehat bila poller hidup. 'idle' (tidak ada data baru) tetap sehat;
    hanya 'stuck' dan 'stopping' yang dianggap gagal.
    """
    return snapshot.get("poller_state") in (
        "ok",
        "idle",
        "running",
        "starting",
    )


class _HealthHandler(BaseHTTPRequestHandler):
    server_version = "NitgenHealth/1.0"

    def _send_json(self, status_code: int, data: dict) -> None:
        body = json.dumps(data, default=str).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status_code: int, body: str, content_type: str) -> None:
        payload = body.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/health", "/healthz"):
                snap = HealthMonitor.snapshot()
                code = 200 if _is_healthy(snap) else 503
                self._send_json(code, {"healthy": code == 200, "state": snap})
            elif path in ("/ready", "/readyz"):
                self._send_json(200, {"ready": True})
            elif path == "/metrics":
                query = self.path.split("?", 1)[1] if "?" in self.path else ""
                if "format=json" in query:
                    self._send_json(200, HealthMonitor.snapshot())
                else:
                    self._send_text(
                        200,
                        _render_prometheus(HealthMonitor.snapshot()),
                        "text/plain; version=0.0.4; charset=utf-8",
                    )
            else:
                self._send_json(404, {"error": "not_found"})
        except Exception as e:
            logger.exception("Gagal menangani request health")
            try:
                self._send_json(500, {"error": f"{type(e).__name__}: {e}"})
            except Exception:
                pass

    def log_message(self, fmt, *args):
        logger.debug("health http: " + (fmt % args))


def _render_prometheus(snap: dict) -> str:
    """Render snapshot jadi format exposition Prometheus."""
    gauges = {
        "nitgen_uptime_seconds": snap.get("uptime_seconds"),
        "nitgen_last_poll_age_seconds": snap.get("last_poll_age_seconds"),
        "nitgen_last_row_age_seconds": snap.get("last_row_age_seconds"),
        "nitgen_last_poll_duration_ms": snap.get("last_poll_duration_ms"),
        "nitgen_consecutive_errors": snap.get("consecutive_errors"),
        "nitgen_queue_depth": snap.get("queue_depth"),
    }
    counters = {
        "nitgen_polls_total": snap.get("total_polls"),
        "nitgen_rows_processed_total": snap.get("total_rows_processed"),
        "nitgen_webhook_sent_ok_total": snap.get("total_sent_ok"),
        "nitgen_webhook_sent_fail_total": snap.get("total_sent_fail"),
        "nitgen_retry_sent_ok_total": snap.get("total_retries_sent"),
        "nitgen_retry_sent_fail_total": snap.get("total_retries_failed"),
    }
    health = {
        "nitgen_healthy": 1 if _is_healthy(snap) else 0,
        "nitgen_stopping": 1 if snap.get("stopping") else 0,
        "nitgen_idle": 1 if snap.get("is_idle") else 0,
    }
    state_map = {
        "ok": 0,
        "idle": 1,
        "running": 2,
        "starting": 3,
        "stuck": 4,
        "stopping": 5,
    }
    out = []
    for name, value in gauges.items():
        out.append(f"# TYPE {name} gauge")
        out.append(f"{name} {0 if value is None else value}")
    for name, value in counters.items():
        out.append(f"# TYPE {name} counter")
        out.append(f"{name} {0 if value is None else value}")
    for name, value in health.items():
        out.append(f"# TYPE {name} gauge")
        out.append(f"{name} {value}")
    out.append("# HELP nitgen_poller_state 0=ok 1=idle 2=running 3=starting 4=stuck 5=stopping")
    out.append("# TYPE nitgen_poller_state gauge")
    out.append(
        f"nitgen_poller_state {state_map.get(snap.get('poller_state'), -1)}"
    )
    return "\n".join(out) + "\n"


class HealthServer:
    def __init__(self, host: str = HEALTH_HOST, port: int = HEALTH_PORT):
        self._host = host
        self._port = port
        self._httpd = None
        self._thread = None

    def start(self) -> None:
        try:
            self._httpd = ThreadingHTTPServer(
                (self._host, self._port), _HealthHandler
            )
            self._httpd.daemon_threads = True
            self._thread = threading.Thread(
                target=self._httpd.serve_forever,
                daemon=True,
                name="health-http",
            )
            self._thread.start()
            logger.info(
                f"Health endpoint aktif di http://{self._host}:{self._port}"
            )
        except Exception as e:
            logger.error(f"Gagal memulai health server: {e}")
            self._httpd = None

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                logger.debug("Gagal menutup health server", exc_info=True)
            finally:
                self._httpd = None
