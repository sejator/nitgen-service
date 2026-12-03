import os
from dotenv import load_dotenv

from src.paths import app_data_dir

_env_programdata = os.path.join(app_data_dir(), ".env")
if os.path.exists(_env_programdata):
    load_dotenv(_env_programdata, override=True)

# Load environment variables
load_dotenv()

def _get_str(name: str, default: str = "") -> str:
    """Ambil string env; nilai kosong/spasi dianggap tidak diisi."""
    value = os.getenv(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


# Webhook and Telegram configurations
_webhook_raw = _get_str("WEBHOOK_URLS")
WEBHOOK_URLS = [u.strip() for u in _webhook_raw.split(",") if u.strip()]
SECRET_KEY = _get_str("SECRET_KEY")
TELEGRAM_TOKEN = _get_str("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = _get_str("TELEGRAM_CHAT_ID")

# Database configurations
DATA_DIR = app_data_dir()
DATABASE_SQLITE = os.path.join(DATA_DIR, "finger_log.db")
MDB_PATH = _get_str("MDB_PATH")
MDB_FILE = os.path.join(MDB_PATH, _get_str("MDB_FILE"))
MDB_PASS = _get_str("MDB_PASS")
def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except (TypeError, ValueError):
        return default


MAX_RETRY = _get_int("MAX_RETRY", 3)
# Mode pengiriman webhook: "all" (kirim ke semua URL) atau "failover"
# (coba URL berikutnya hanya jika URL sebelumnya gagal).
WEBHOOK_MODE = _get_str("WEBHOOK_MODE", "all").lower()
NOTIFY_RESTART = _get_str("NOTIFY_RESTART", "True").lower() in ("1", "true", "yes", "on")
NOTIFY_ATTENDANCE = _get_str("NOTIFY_ATTENDANCE", "False").lower() in ("1", "true", "yes", "on")
NOTIFY_WEBHOOK_ERROR = _get_str("NOTIFY_WEBHOOK_ERROR", "True").lower() in ("1", "true", "yes", "on")
NOTIFY_COOLDOWN_SECONDS = _get_int("NOTIFY_COOLDOWN_SECONDS", 300)
POLL_INTERVAL = _get_int("POLL_INTERVAL", 20)
RETRY_INTERVAL = _get_int("RETRY_INTERVAL", 60)

# Health HTTP endpoint
HEALTH_HOST = _get_str("HEALTH_HOST", "127.0.0.1")
HEALTH_PORT = _get_int("HEALTH_PORT", 8787)
HEALTH_STALE_SECONDS = _get_int("HEALTH_STALE_SECONDS", 120)
# Poll dianggap 'stuck' bila error beruntun >= ambang ini
HEALTH_ERROR_THRESHOLD = _get_int("HEALTH_ERROR_THRESHOLD", 3)

# Heartbeat Telegram periodik (detik); 0 = nonaktif
HEARTBEAT_INTERVAL = _get_int("HEARTBEAT_INTERVAL", 1800)

# Retry backoff (exponential): delay = min(BACKOFF_MAX, BACKOFF_BASE * 2^(n-1))
BACKOFF_BASE = _get_int("BACKOFF_BASE", 15)
BACKOFF_MAX = _get_int("BACKOFF_MAX", 3600)
