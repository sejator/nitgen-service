import contextlib
import logging
import os
import sqlite3
import threading
import time

import pyodbc

from src.config import DATABASE_SQLITE, MDB_FILE, MDB_PASS

logger = logging.getLogger(__name__)

# Nonaktifkan pooling bawaan pyodbc agar Jet/ACE tidak menahan handle
# setelah close() dan menghasilkan 'Too many client tasks' (-1036).
try:
    pyodbc.pooling = False
except Exception:
    logger.debug('Tidak bisa menonaktifkan pyodbc.pooling', exc_info=True)

# Semua akses MDB diserialisasi lewat satu lock + satu koneksi bersama.
_ODBC_LOCK = threading.RLock()
_ODBC_CONN = None
_ODBC_LAST_USE = 0.0
_ODBC_RETRY_AT = 0.0
_ODBC_FAIL_STREAK = 0

# Koneksi dibiarkan terbuka cukup lama: poller berjalan tiap ~60s,
# jadi idle-close di 60s justru membuat connect/close baru setiap siklus
# yang memperparah akumulasi handle Jet/ACE (-1036 Too many client tasks).
_ODBC_IDLE_CLOSE_SEC = 300
_ODBC_CONNECT_TIMEOUT = 15
_ODBC_RETRY_BASE = 5
_ODBC_RETRY_MAX = 120

# SQLSTATE yang menandakan koneksi sudah tidak bisa dipakai lagi.
_ODBC_FATAL_STATES = {'08001', '08003', '08004', '08006', '08007', '08S01'}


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
    def resolve_access_driver() -> str:
        drivers = [d for d in pyodbc.drivers() if "Microsoft Access Driver" in d]
        for preferred in ("Microsoft Access Driver (*.mdb, *.accdb)", "Microsoft Access Driver (*.mdb)"):
            if preferred in drivers:
                return preferred
        if drivers:
            return drivers[0]
        raise pyodbc.Error('Driver ODBC Microsoft Access (ACE/Jet) tidak ditemukan di sistem.')

    @staticmethod
    def _odbc_conn_str():
        if not MDB_FILE or not os.path.exists(MDB_FILE):
            raise pyodbc.Error('File database MDB tidak ditemukan: ' + MDB_FILE)
        driver = DatabaseConnection.resolve_access_driver()
        parts = ['DRIVER={' + driver + '}', 'DBQ=' + os.path.abspath(MDB_FILE)]
        if MDB_PASS:
            parts.append('PWD=' + MDB_PASS)
        return ';'.join(parts)

    @staticmethod
    def get_odbc_connection():
        """Kompatibilitas: koneksi ODBC bersama (jangan ditutup oleh pemanggil)."""
        with _ODBC_LOCK:
            return DatabaseConnection._get_odbc_locked()

    @staticmethod
    def _close_odbc_locked() -> None:
        global _ODBC_CONN
        conn, _ODBC_CONN = _ODBC_CONN, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.debug('Gagal menutup koneksi ODBC', exc_info=True)

    @staticmethod
    def _odbc_is_fatal(exc: Exception) -> bool:
        try:
            state = str(getattr(exc, 'args', ('', ''))[0] or '')
            return state in _ODBC_FATAL_STATES
        except Exception:
            return False

    @staticmethod
    def _get_odbc_locked():
        global _ODBC_CONN, _ODBC_LAST_USE, _ODBC_FAIL_STREAK, _ODBC_RETRY_AT
        now = time.monotonic()
        if now < _ODBC_RETRY_AT:
            raise pyodbc.OperationalError(
                'ODBC cooldown aktif, percobaan berikutnya dalam '
                f'{int(_ODBC_RETRY_AT - now) + 1}s'
            )
        if _ODBC_CONN is not None and (now - _ODBC_LAST_USE) > _ODBC_IDLE_CLOSE_SEC:
            DatabaseConnection._close_odbc_locked()
        if _ODBC_CONN is None:
            conn_str = DatabaseConnection._odbc_conn_str()
            try:
                _ODBC_CONN = pyodbc.connect(
                    conn_str,
                    autocommit=True,
                    timeout=_ODBC_CONNECT_TIMEOUT,
                )
            except pyodbc.Error as e:
                _ODBC_FAIL_STREAK += 1
                delay = min(
                    _ODBC_RETRY_MAX,
                    _ODBC_RETRY_BASE * (2 ** (_ODBC_FAIL_STREAK - 1)),
                )
                _ODBC_RETRY_AT = time.monotonic() + delay
                logger.error(
                    'Gagal koneksi ke database ODBC (gagal berturut-turut: '
                    f'{_ODBC_FAIL_STREAK}, cooldown {delay}s): {e}'
                )
                raise
        _ODBC_FAIL_STREAK = 0
        _ODBC_RETRY_AT = 0.0
        _ODBC_LAST_USE = time.monotonic()
        return _ODBC_CONN

    @staticmethod
    @contextlib.contextmanager
    def odbc_cursor(retries: int = 1):
        """Koneksi ODBC bersama + lock; cursor ditutup otomatis."""
        global _ODBC_CONN, _ODBC_LAST_USE
        attempts = max(1, int(retries) + 1)
        with _ODBC_LOCK:
            for attempt in range(attempts):
                conn = DatabaseConnection._get_odbc_locked()
                cursor = None
                try:
                    cursor = conn.cursor()
                except pyodbc.Error as exc:
                    DatabaseConnection._close_odbc_locked()
                    if attempt + 1 < attempts:
                        continue
                    logger.error('Gagal membuat cursor ODBC: ' + str(exc))
                    raise
                try:
                    yield cursor
                except pyodbc.Error as exc:
                    if DatabaseConnection._odbc_is_fatal(exc):
                        DatabaseConnection._close_odbc_locked()
                    raise
                finally:
                    if cursor is not None:
                        try:
                            cursor.close()
                        except Exception:
                            logger.debug('Gagal menutup cursor ODBC', exc_info=True)
                    _ODBC_LAST_USE = time.monotonic()
                return


    @staticmethod
    def create_db():
        """Buat folder db dan tabel logs bila belum ada."""
        try:
            os.makedirs(os.path.dirname(DATABASE_SQLITE) or ".", exist_ok=True)
            conn = sqlite3.connect(DATABASE_SQLITE, timeout=30)
            cursor = conn.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
            except sqlite3.Error:
                pass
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
            if "idempotency_key" not in existing_cols:
                cursor.execute("ALTER TABLE logs ADD COLUMN idempotency_key TEXT")
                logger.info("Migrasi: kolom idempotency_key ditambahkan ke tabel logs.")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_pin ON logs(pin)")
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_event_time ON logs(event_time)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_next_attempt "
                "ON logs(next_attempt_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_logs_idempotency_key "
                "ON logs(idempotency_key)"
            )
            conn.commit()
            conn.close()
            logger.info("Database dan tabel logs siap.")
        except sqlite3.Error as e:
            logger.error(f"Gagal membuat table SQLite: {e}")
            raise
