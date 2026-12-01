import os
from datetime import datetime
import logging

from src.paths import APP_SLUG, app_data_dir

logger = logging.getLogger(__name__)

FALLBACK_TIMESTAMP_FILE = os.path.join(
    os.getenv("PROGRAMDATA") or r"C:\ProgramData",
    APP_SLUG,
    "timestamp.txt",
)


def _candidate_timestamp_files() -> list[str]:
    paths: list[str] = []
    primary = os.path.join(app_data_dir(), "timestamp.txt")
    paths.append(primary)
    if os.path.normcase(os.path.abspath(FALLBACK_TIMESTAMP_FILE)) != os.path.normcase(os.path.abspath(primary)):
        paths.append(FALLBACK_TIMESTAMP_FILE)
    return paths


class TimestampManager:
    TIMESTAMP_FILE = os.path.join(app_data_dir(), "timestamp.txt")

    @staticmethod
    def get_timestamp_file_path() -> str:
        for p in _candidate_timestamp_files():
            if os.path.exists(p):
                return p
        return os.path.join(app_data_dir(), "timestamp.txt")

    @staticmethod
    def read_last_timestamp_text() -> str | None:
        for p in _candidate_timestamp_files():
            try:
                if not os.path.exists(p):
                    continue
                with open(p, "r", encoding="utf-8") as file:
                    raw = file.read().strip()
                if raw:
                    return raw
            except Exception as e:
                logger.error(f"Gagal membaca timestamp dari {p}: {e}")
        return None

    @staticmethod
    def write_last_timestamp(timestamp: datetime):
        target = os.path.join(app_data_dir(), "timestamp.txt")
        TimestampManager.TIMESTAMP_FILE = target
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as file:
                file.write(timestamp.strftime("%Y-%m-%d %H:%M:%S"))
            logger.info(f"Timestamp terakhir: {timestamp}")
        except Exception as e:
            logger.error(f"Gagal menyimpan timestamp: {e}")

    @staticmethod
    def read_last_timestamp() -> datetime:
        target = os.path.join(app_data_dir(), "timestamp.txt")
        TimestampManager.TIMESTAMP_FILE = target
        try:
            raw = TimestampManager.read_last_timestamp_text()
            if raw is None:
                if not os.path.exists(target):
                    logger.info(f"File {target} berhasil dibuat.")
                TimestampManager.write_last_timestamp(datetime.now())
                return datetime.now()
            if not raw:
                TimestampManager.write_last_timestamp(datetime.now())
                return datetime.now()
            return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        except Exception as e:
            logger.error(f"Gagal memabaca timestamp: {e}")
            return datetime.now()
