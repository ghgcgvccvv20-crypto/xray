import socket
import time
import urllib.request
from typing import Any

import psutil

from app import xray_manager


def get_system_metrics() -> dict[str, Any]:
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    boot_ts = psutil.boot_time()
    uptime_sec = max(0, int(time.time() - boot_ts))

    return {
        "cpu_percent": round(psutil.cpu_percent(interval=None), 1),
        "cpu_cores": psutil.cpu_count() or 1,
        "ram_used": mem.used,
        "ram_total": mem.total,
        "ram_percent": round(mem.percent, 1),
        "disk_used": disk.used,
        "disk_total": disk.total,
        "disk_percent": round(disk.percent, 1),
        "uptime_seconds": uptime_sec,
        "xray_running": xray_manager.is_xray_running(),
        "xray_version": xray_manager.get_xray_version(),
        "xray_installed": xray_manager.xray_available(),
    }


def detect_public_ip() -> str:
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                ip = resp.read().decode("utf-8").strip()
                if ip and len(ip) <= 45:
                    return ip
        except Exception:
            continue
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return ""
