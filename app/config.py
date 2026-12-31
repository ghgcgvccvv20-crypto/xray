import os
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent

PANEL_HOST = os.getenv("MRLV_HOST", "0.0.0.0")
PANEL_PORT = int(os.getenv("MRLV_PORT", "2053"))

DATA_DIR = Path(os.getenv("MRLV_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = Path(os.getenv("MRLV_DB_PATH", str(DATA_DIR / "mrlv.db")))

XRAY_BIN = Path(os.getenv("MRLV_XRAY_BIN", "/usr/local/bin/xray"))
XRAY_CONFIG_PATH = Path(os.getenv("MRLV_XRAY_CONFIG", "/usr/local/etc/xray/config.json"))
XRAY_API_PORT = int(os.getenv("MRLV_XRAY_API_PORT", "10085"))
XRAY_LOG_LEVEL = os.getenv("MRLV_XRAY_LOG_LEVEL", "warning")

# "systemd" (Linux VPS with systemd unit `xray`) or "process" (Docker / local dev)
SERVICE_MODE = os.getenv("MRLV_SERVICE_MODE", "systemd").strip().lower()
XRAY_SERVICE_NAME = os.getenv("MRLV_XRAY_SERVICE", "xray")

ADMIN_USER = os.getenv("MRLV_ADMIN_USER", "admin")
ADMIN_PASS = os.getenv("MRLV_ADMIN_PASS", "")
SECRET_KEY = os.getenv("MRLV_SECRET_KEY", "")
SESSION_TTL_SECONDS = int(os.getenv("MRLV_SESSION_TTL", str(60 * 60 * 24 * 7)))
COOKIE_NAME = "mrlv_session"
COOKIE_SECURE = _env_bool("MRLV_COOKIE_SECURE", False)

STATS_SYNC_INTERVAL = int(os.getenv("MRLV_STATS_INTERVAL", "30"))
PUBLIC_HOST = os.getenv("MRLV_PUBLIC_HOST", "")
