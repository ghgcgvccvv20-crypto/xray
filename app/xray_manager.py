import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode

from app import config

_proc_lock = threading.Lock()
_managed_proc: Optional[subprocess.Popen] = None


def xray_available() -> bool:
    return config.XRAY_BIN.exists() and os.access(config.XRAY_BIN, os.X_OK)


def get_xray_version() -> str:
    if not xray_available():
        return "не установлен"
    try:
        res = subprocess.run(
            [str(config.XRAY_BIN), "version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            first_line = res.stdout.splitlines()[0].strip()
            match = re.search(r"Xray\s+([\d.]+)", first_line)
            return match.group(1) if match else first_line
    except Exception:
        pass
    return "неизвестно"


def parse_x25519_output(output: str) -> dict[str, str]:
    """Parses `xray x25519` output across both legacy and newer Xray-core versions.

    Supports:
      - `Private key: ...` / `Public key: ...`
      - `PrivateKey: ...` / `Password: ...` (Xray 25.9+)
      - `PrivateKey: ...` / `PublicKey: ...`
    """
    private_key = ""
    public_key = ""
    for line in output.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        norm = re.sub(r"[\s_-]+", "", k.strip().lower())
        val = v.strip()
        if norm == "privatekey" and not private_key:
            private_key = val
        elif norm in {"publickey", "password"} and not public_key:
            public_key = val

    if not private_key or not public_key:
        raise ValueError(f"Не удалось разобрать вывод xray x25519: {output!r}")

    return {
        "private_key": private_key,
        "public_key": public_key,
        "short_id": secrets.token_hex(4),
    }


def generate_reality_keys() -> dict[str, str]:
    if not xray_available():
        raise FileNotFoundError(
            f"Бинарник Xray не найден по пути {config.XRAY_BIN}. "
            "Установите Xray-core или укажите MRLV_XRAY_BIN."
        )
    res = subprocess.run(
        [str(config.XRAY_BIN), "x25519"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return parse_x25519_output(res.stdout)


def build_xray_config(inbounds_db: list[dict[str, Any]]) -> dict[str, Any]:
    now_ts = int(time.time())
    xray_inbounds: list[dict[str, Any]] = [
        {
            "listen": "127.0.0.1",
            "port": config.XRAY_API_PORT,
            "protocol": "dokodemo-door",
            "settings": {"address": "127.0.0.1"},
            "tag": "api",
        }
    ]

    for ib in inbounds_db:
        if not ib.get("enabled", True):
            continue

        network = ib.get("network", "tcp")
        security = ib.get("security", "reality")
        clients_cfg = []

        for c in ib.get("clients", []):
            if not c.get("enabled", True):
                continue
            limit_gb = float(c.get("limit_gb", 0) or 0)
            expiry_ts = int(c.get("expiry_ts", 0) or 0)
            used = int(c.get("up", 0) or 0) + int(c.get("down", 0) or 0)
            if limit_gb > 0 and used >= limit_gb * (1024 ** 3):
                continue
            if expiry_ts > 0 and expiry_ts <= now_ts:
                continue

            client_entry: dict[str, Any] = {
                "id": c["uuid"],
                "email": c["email"],
                "level": 0,
            }
            if network == "tcp" and security in {"reality", "tls"}:
                client_entry["flow"] = c.get("flow") or "xtls-rprx-vision"
            clients_cfg.append(client_entry)

        stream_settings: dict[str, Any] = {
            "network": network,
            "security": security,
        }

        if security == "reality":
            server_names = ib.get("server_names") or []
            if isinstance(server_names, str):
                server_names = [s.strip() for s in server_names.split(",") if s.strip()]
            short_ids = ib.get("short_ids") or []
            if isinstance(short_ids, str):
                short_ids = [s.strip() for s in short_ids.split(",") if s.strip()]
            stream_settings["realitySettings"] = {
                "show": False,
                "dest": ib.get("dest") or "www.microsoft.com:443",
                "xver": 0,
                "serverNames": server_names,
                "privateKey": ib.get("private_key", ""),
                "shortIds": short_ids,
            }
        elif security == "tls":
            cert = ib.get("tls_cert_path", "")
            key = ib.get("tls_key_path", "")
            tls_settings: dict[str, Any] = {
                "serverName": (ib.get("server_names") or [""])[0] if ib.get("server_names") else "",
            }
            if cert and key:
                tls_settings["certificates"] = [
                    {"certificateFile": cert, "keyFile": key}
                ]
            stream_settings["tlsSettings"] = tls_settings

        if network == "grpc":
            stream_settings["grpcSettings"] = {
                "serviceName": ib.get("grpc_service_name") or "mrlv-grpc",
                "multiMode": False,
            }
        elif network == "ws":
            ws_settings: dict[str, Any] = {
                "path": ib.get("ws_path") or "/",
            }
            ws_host = (ib.get("ws_host") or "").strip()
            if ws_host:
                ws_settings["headers"] = {"Host": ws_host}
            stream_settings["wsSettings"] = ws_settings

        inbound_entry: dict[str, Any] = {
            "tag": f"inbound-{ib['id']}",
            "listen": ib.get("listen") or "0.0.0.0",
            "port": int(ib["port"]),
            "protocol": ib.get("protocol", "vless"),
            "settings": {
                "clients": clients_cfg,
                "decryption": "none",
            },
            "streamSettings": stream_settings,
        }
        if ib.get("sniffing_enabled", True):
            inbound_entry["sniffing"] = {
                "enabled": True,
                "destOverride": ["http", "tls", "quic"],
                "routeOnly": True,
            }

        xray_inbounds.append(inbound_entry)

    return {
        "log": {"loglevel": config.XRAY_LOG_LEVEL},
        "api": {
            "tag": "api",
            "services": ["HandlerService", "StatsService"],
        },
        "stats": {},
        "policy": {
            "levels": {
                "0": {
                    "statsUserUplink": True,
                    "statsUserDownlink": True,
                }
            },
            "system": {
                "statsInboundUplink": True,
                "statsInboundDownlink": True,
                "statsOutboundUplink": True,
                "statsOutboundDownlink": True,
            },
        },
        "inbounds": xray_inbounds,
        "outbounds": [
            {"protocol": "freedom", "tag": "direct"},
            {"protocol": "blackhole", "tag": "block"},
        ],
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "rules": [
                {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
                {"type": "field", "ip": ["geoip:private"], "outboundTag": "block"},
            ],
        },
    }


def _write_and_validate_config(cfg: dict[str, Any]) -> tuple[bool, str]:
    config.XRAY_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(cfg, indent=2, ensure_ascii=False)

    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix="xray-test-",
        suffix=".json",
        dir=str(config.XRAY_CONFIG_PATH.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(raw)

        if xray_available():
            check = subprocess.run(
                [str(config.XRAY_BIN), "run", "-test", "-config", str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if check.returncode != 0:
                err = (check.stderr or check.stdout or "Ошибка проверки config.json").strip()
                return False, err

        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, config.XRAY_CONFIG_PATH)
        return True, "Конфиг сохранён"
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def is_xray_running() -> bool:
    if config.SERVICE_MODE == "systemd":
        if not shutil.which("systemctl"):
            return False
        try:
            res = subprocess.run(
                ["systemctl", "is-active", config.XRAY_SERVICE_NAME],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return res.stdout.strip() == "active"
        except Exception:
            return False
    with _proc_lock:
        return _managed_proc is not None and _managed_proc.poll() is None


def start_xray() -> tuple[bool, str]:
    if not xray_available():
        return False, f"Бинарник Xray не найден ({config.XRAY_BIN})"
    if not config.XRAY_CONFIG_PATH.exists():
        return False, f"Файл конфигурации не найден ({config.XRAY_CONFIG_PATH})"

    if config.SERVICE_MODE == "systemd":
        res = subprocess.run(
            ["systemctl", "start", config.XRAY_SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return (res.returncode == 0, (res.stderr or "Xray запущен").strip())

    global _managed_proc
    with _proc_lock:
        if _managed_proc is not None and _managed_proc.poll() is None:
            return True, "Xray уже запущен"
        _managed_proc = subprocess.Popen(
            [str(config.XRAY_BIN), "run", "-config", str(config.XRAY_CONFIG_PATH)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    time.sleep(0.4)
    if _managed_proc.poll() is not None:
        err = (_managed_proc.stderr.read().decode("utf-8", errors="ignore") if _managed_proc.stderr else "").strip()
        return False, err or "Xray аварийно завершился при запуске"
    return True, "Xray запущен"


def stop_xray() -> tuple[bool, str]:
    if config.SERVICE_MODE == "systemd":
        res = subprocess.run(
            ["systemctl", "stop", config.XRAY_SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return (res.returncode == 0, (res.stderr or "Xray остановлен").strip())

    global _managed_proc
    with _proc_lock:
        if _managed_proc is None or _managed_proc.poll() is not None:
            _managed_proc = None
            return True, "Xray уже остановлен"
        _managed_proc.terminate()
        try:
            _managed_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _managed_proc.kill()
        _managed_proc = None
    return True, "Xray остановлен"


def restart_xray() -> tuple[bool, str]:
    if not xray_available():
        return False, f"Бинарник Xray не найден ({config.XRAY_BIN})"
    if config.SERVICE_MODE == "systemd":
        res = subprocess.run(
            ["systemctl", "restart", config.XRAY_SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return (res.returncode == 0, (res.stderr or "Xray перезапущен").strip())

    stop_xray()
    return start_xray()


def apply_and_restart(inbounds_db: list[dict[str, Any]], restart: bool = True) -> tuple[bool, str]:
    cfg = build_xray_config(inbounds_db)
    ok, msg = _write_and_validate_config(cfg)
    if not ok:
        return False, msg
    if not restart:
        return True, msg
    if not xray_available():
        return True, "config.json сохранён (бинарник Xray не найден — перезапуск пропущен)"
    return restart_xray()


def build_vless_link(inbound: dict[str, Any], client: dict[str, Any], public_host: str) -> str:
    host = (public_host or "").strip() or "YOUR_SERVER_IP"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = int(inbound["port"])
    network = inbound.get("network", "tcp")
    security = inbound.get("security", "reality")

    params: dict[str, str] = {
        "encryption": "none",
        "type": network,
        "security": security,
    }

    if security == "reality":
        server_names = inbound.get("server_names") or []
        short_ids = inbound.get("short_ids") or []
        params["fp"] = inbound.get("fingerprint") or "chrome"
        if inbound.get("public_key"):
            params["pbk"] = inbound["public_key"]
        if server_names:
            params["sni"] = server_names[0]
        if short_ids:
            params["sid"] = short_ids[0]
        params["spx"] = "/"
    elif security == "tls":
        server_names = inbound.get("server_names") or []
        if server_names:
            params["sni"] = server_names[0]
        params["fp"] = inbound.get("fingerprint") or "chrome"

    if network == "tcp" and security in {"reality", "tls"}:
        params["flow"] = client.get("flow") or "xtls-rprx-vision"
    elif network == "grpc":
        params["serviceName"] = inbound.get("grpc_service_name") or "mrlv-grpc"
    elif network == "ws":
        params["path"] = inbound.get("ws_path") or "/"
        if inbound.get("ws_host"):
            params["host"] = inbound["ws_host"]

    tag = f"{inbound.get('remark', 'mrlv')}-{client.get('email', 'user')}"
    return f"vless://{client['uuid']}@{host}:{port}?{urlencode(params)}#{quote(tag, safe='')}"
