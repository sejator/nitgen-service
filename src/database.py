import sqlite3
import pyodbc
import logging
import os
from src.config import DATABASE_SQLITE, MDB_FILE, MDB_PASS

logger = logging.getLogger(__name__)


class DatabaseConnection:
    @staticmethod
    def get_sqlite_connection():
        try:
            # timeout=30 agar tidak langsung 'database is locked' saat ada
            # penulisan bersamaan dari thread poller & retry.
            conn = sqlite3.connect(DATABASE_SQLITE, timeout=30)
            # WAL memungkinkan pembaca & penulis berjalan bersamaan.
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            return conn
        except sqlite3.Error as e:
            logger.error(f"Gagal koneksi ke database SQLite: {e}")
            raise

    @staticmethod
    def get_odbc_connection():
        try:
            conn = pyodbc.connect(
                f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={MDB_FILE};PWD={MDB_PASS}"
            )
            return conn
        except pyodbc.Error as e:
            logger.error(f"Gagal koneksi ke database ODBC: {e}")
            raise

    @staticmethod
    def create_db():
        """Buat folder db dan tabel logs bila belum ada."""
        try:
            os.makedirs(os.path.dirname(DATABASE_SQLITE) or ".", exist_ok=True)
            conn = sqlite3.connect(DATABASE_SQLITE, timeout=30)
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload TEXT NOT NULL,
                    signature TEXT NOT NULL,
                    webhook_url TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_retry_count ON logs(retry_count)"
            )
            # Migrasi ringan: tambah kolom next_attempt_at untuk backoff retry
            cursor.execute("PRAGMA table_info(logs)")
            existing_cols = {row[1] for row in cursor.fetchall()}
            if "next_attempt_at" not in existing_cols:
                cursor.execute("ALTER TABLE logs ADD COLUMN next_attempt_at TEXT")
                logger.info(
                    "Migrasi: kolom next_attempt_at ditambahkan ke tabel logs."
                )
            if "trace_id" not in existing_cols:
                cursor.execute("ALTER TABLE logs ADD COLUMN trace_id TEXT")
                logger.info(
                    "Migrasi: kolom trace_id ditambahkan ke tabel logs."
                )
            if "pin" not in existing_cols:
                cursor.execute("ALTER TABLE logs ADD COLUMN pin TEXT")
                logger.info("Migrasi: kolom pin ditambahkan ke tabel logs.")
            if "event_time" not in existing_cols:
                cursor.execute("ALTER TABLE logs ADD COLUMN event_time TEXT")
                logger.info("Migrasi: kolom event_time ditambahkan ke tabel logs.")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_pin ON logs(pin)")
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_event_time ON logs(event_time)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_next_attempt "
                "ON logs(next_attempt_at)"
            )
            conn.commit()
            conn.close()
            logger.info("Database dan tabel logs siap.")
        except sqlite3.Error as e:
            logger.error(f"Gagal membuat table SQLite: {e}")
            raise
