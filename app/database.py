import json
import secrets
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import aiosqlite

from app import config


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inbounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    remark TEXT NOT NULL,
    protocol TEXT NOT NULL DEFAULT 'vless',
    listen TEXT NOT NULL DEFAULT '0.0.0.0',
    port INTEGER NOT NULL UNIQUE,
    network TEXT NOT NULL DEFAULT 'tcp',
    security TEXT NOT NULL DEFAULT 'reality',
    dest TEXT NOT NULL DEFAULT 'www.microsoft.com:443',
    server_names TEXT NOT NULL DEFAULT '["www.microsoft.com"]',
    private_key TEXT NOT NULL DEFAULT '',
    public_key TEXT NOT NULL DEFAULT '',
    short_ids TEXT NOT NULL DEFAULT '[]',
    grpc_service_name TEXT NOT NULL DEFAULT '',
    ws_path TEXT NOT NULL DEFAULT '/',
    ws_host TEXT NOT NULL DEFAULT '',
    tls_cert_path TEXT NOT NULL DEFAULT '',
    tls_key_path TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT 'chrome',
    sniffing_enabled INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inbound_id INTEGER NOT NULL,
    email TEXT NOT NULL UNIQUE,
    uuid TEXT NOT NULL,
    flow TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    limit_gb REAL NOT NULL DEFAULT 0,
    expiry_ts INTEGER NOT NULL DEFAULT 0,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (inbound_id) REFERENCES inbounds(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_clients_inbound_id ON clients(inbound_id);
CREATE INDEX IF NOT EXISTS idx_clients_email ON clients(email);
"""


async def connect() -> aiosqlite.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(str(config.DB_PATH))
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    await db.execute("PRAGMA foreign_keys=ON;")
    return db


async def init_db() -> tuple[str, Optional[str]]:
    from app.auth import hash_password

    db = await connect()
    generated_password: Optional[str] = None
    try:
        await db.executescript(SCHEMA_SQL)

        cur = await db.execute("SELECT value FROM settings WHERE key = 'secret_key'")
        row = await cur.fetchone()
        if config.SECRET_KEY:
            secret_key = config.SECRET_KEY
        elif row:
            secret_key = row["value"]
        else:
            secret_key = secrets.token_urlsafe(48)
            await db.execute(
                "INSERT INTO settings (key, value) VALUES ('secret_key', ?)",
                (secret_key,),
            )

        cur = await db.execute("SELECT value FROM settings WHERE key = 'public_host'")
        if not await cur.fetchone():
            await db.execute(
                "INSERT INTO settings (key, value) VALUES ('public_host', ?)",
                (config.PUBLIC_HOST,),
            )

        cur = await db.execute("SELECT COUNT(*) AS cnt FROM users")
        count_row = await cur.fetchone()
        if count_row["cnt"] == 0:
            password = config.ADMIN_PASS
            if not password:
                password = secrets.token_urlsafe(12)
                generated_password = password
            await db.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (config.ADMIN_USER, hash_password(password), utc_now_iso()),
            )

        await db.commit()
        return secret_key, generated_password
    finally:
        await db.close()


def _deserialize_inbound(row: aiosqlite.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["server_names"] = json.loads(d.get("server_names") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["server_names"] = []
    try:
        d["short_ids"] = json.loads(d.get("short_ids") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["short_ids"] = []
    d["sniffing_enabled"] = bool(d["sniffing_enabled"])
    d["enabled"] = bool(d["enabled"])
    return d


def _deserialize_client(row: aiosqlite.Row) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d["enabled"])
    return d


async def get_setting(key: str, default: str = "") -> str:
    db = await connect()
    try:
        cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row["value"] if row else default
    finally:
        await db.close()


async def set_setting(key: str, value: str) -> None:
    db = await connect()
    try:
        await db.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        await db.commit()
    finally:
        await db.close()


async def get_user_by_username(username: str) -> Optional[dict[str, Any]]:
    db = await connect()
    try:
        cur = await db.execute("SELECT * FROM users WHERE username = ?", (username,))
        row = await cur.fetchone()
        return dict(row) if row else None
    finally:
        await db.close()


async def update_user_credentials(user_id: int, username: str, password_hash: str) -> None:
    db = await connect()
    try:
        await db.execute(
            "UPDATE users SET username = ?, password_hash = ? WHERE id = ?",
            (username, password_hash, user_id),
        )
        await db.commit()
    finally:
        await db.close()


async def list_inbounds(include_clients: bool = True) -> list[dict[str, Any]]:
    db = await connect()
    try:
        cur = await db.execute("SELECT * FROM inbounds ORDER BY id ASC")
        rows = await cur.fetchall()
        inbounds = [_deserialize_inbound(r) for r in rows]

        if include_clients and inbounds:
            cur = await db.execute("SELECT * FROM clients ORDER BY id ASC")
            all_clients = [_deserialize_client(r) for r in await cur.fetchall()]
            by_inbound: dict[int, list[dict[str, Any]]] = {}
            for c in all_clients:
                by_inbound.setdefault(c["inbound_id"], []).append(c)
            for ib in inbounds:
                ib["clients"] = by_inbound.get(ib["id"], [])
        else:
            for ib in inbounds:
                ib["clients"] = []
        return inbounds
    finally:
        await db.close()


async def get_inbound(inbound_id: int, include_clients: bool = True) -> Optional[dict[str, Any]]:
    db = await connect()
    try:
        cur = await db.execute("SELECT * FROM inbounds WHERE id = ?", (inbound_id,))
        row = await cur.fetchone()
        if not row:
            return None
        ib = _deserialize_inbound(row)
        if include_clients:
            cur = await db.execute(
                "SELECT * FROM clients WHERE inbound_id = ? ORDER BY id ASC",
                (inbound_id,),
            )
            ib["clients"] = [_deserialize_client(r) for r in await cur.fetchall()]
        else:
            ib["clients"] = []
        return ib
    finally:
        await db.close()


async def create_inbound(data: dict[str, Any]) -> dict[str, Any]:
    db = await connect()
    try:
        cur = await db.execute(
            """
            INSERT INTO inbounds (
                remark, protocol, listen, port, network, security,
                dest, server_names, private_key, public_key, short_ids,
                grpc_service_name, ws_path, ws_host, tls_cert_path, tls_key_path,
                fingerprint, sniffing_enabled, enabled, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["remark"],
                data.get("protocol", "vless"),
                data.get("listen", "0.0.0.0"),
                int(data["port"]),
                data.get("network", "tcp"),
                data.get("security", "reality"),
                data.get("dest", "www.microsoft.com:443"),
                json.dumps(data.get("server_names", []), ensure_ascii=False),
                data.get("private_key", ""),
                data.get("public_key", ""),
                json.dumps(data.get("short_ids", []), ensure_ascii=False),
                data.get("grpc_service_name", ""),
                data.get("ws_path", "/"),
                data.get("ws_host", ""),
                data.get("tls_cert_path", ""),
                data.get("tls_key_path", ""),
                data.get("fingerprint", "chrome"),
                1 if data.get("sniffing_enabled", True) else 0,
                1 if data.get("enabled", True) else 0,
                utc_now_iso(),
            ),
        )
        await db.commit()
        new_id = cur.lastrowid
    finally:
        await db.close()
    return await get_inbound(int(new_id))  # type: ignore[return-value]


async def update_inbound(inbound_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    existing = await get_inbound(inbound_id, include_clients=False)
    if not existing:
        return None
    merged = {**existing, **data}
    db = await connect()
    try:
        await db.execute(
            """
            UPDATE inbounds SET
                remark = ?, listen = ?, port = ?, network = ?, security = ?,
                dest = ?, server_names = ?, private_key = ?, public_key = ?, short_ids = ?,
                grpc_service_name = ?, ws_path = ?, ws_host = ?, tls_cert_path = ?, tls_key_path = ?,
                fingerprint = ?, sniffing_enabled = ?, enabled = ?
            WHERE id = ?
            """,
            (
                merged["remark"],
                merged["listen"],
                int(merged["port"]),
                merged["network"],
                merged["security"],
                merged["dest"],
                json.dumps(merged["server_names"], ensure_ascii=False),
                merged["private_key"],
                merged["public_key"],
                json.dumps(merged["short_ids"], ensure_ascii=False),
                merged["grpc_service_name"],
                merged["ws_path"],
                merged["ws_host"],
                merged["tls_cert_path"],
                merged["tls_key_path"],
                merged["fingerprint"],
                1 if merged["sniffing_enabled"] else 0,
                1 if merged["enabled"] else 0,
                inbound_id,
            ),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_inbound(inbound_id)


async def delete_inbound(inbound_id: int) -> bool:
    db = await connect()
    try:
        cur = await db.execute("DELETE FROM inbounds WHERE id = ?", (inbound_id,))
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


async def get_client(client_id: int) -> Optional[dict[str, Any]]:
    db = await connect()
    try:
        cur = await db.execute("SELECT * FROM clients WHERE id = ?", (client_id,))
        row = await cur.fetchone()
        return _deserialize_client(row) if row else None
    finally:
        await db.close()


async def create_client(data: dict[str, Any]) -> dict[str, Any]:
    db = await connect()
    try:
        cur = await db.execute(
            """
            INSERT INTO clients (
                inbound_id, email, uuid, flow, enabled, limit_gb, expiry_ts, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(data["inbound_id"]),
                data["email"],
                data["uuid"],
                data.get("flow", ""),
                1 if data.get("enabled", True) else 0,
                float(data.get("limit_gb", 0)),
                int(data.get("expiry_ts", 0)),
                utc_now_iso(),
            ),
        )
        await db.commit()
        new_id = cur.lastrowid
    finally:
        await db.close()
    return await get_client(int(new_id))  # type: ignore[return-value]


async def update_client(client_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    existing = await get_client(client_id)
    if not existing:
        return None
    merged = {**existing, **data}
    db = await connect()
    try:
        await db.execute(
            """
            UPDATE clients SET
                email = ?, uuid = ?, flow = ?, enabled = ?, limit_gb = ?, expiry_ts = ?
            WHERE id = ?
            """,
            (
                merged["email"],
                merged["uuid"],
                merged["flow"],
                1 if merged["enabled"] else 0,
                float(merged["limit_gb"]),
                int(merged["expiry_ts"]),
                client_id,
            ),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_client(client_id)


async def reset_client_traffic(client_id: int) -> Optional[dict[str, Any]]:
    db = await connect()
    try:
        await db.execute("UPDATE clients SET up = 0, down = 0 WHERE id = ?", (client_id,))
        await db.commit()
    finally:
        await db.close()
    return await get_client(client_id)


async def delete_client(client_id: int) -> bool:
    db = await connect()
    try:
        cur = await db.execute("DELETE FROM clients WHERE id = ?", (client_id,))
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


async def add_traffic_deltas(
    user_deltas: dict[str, tuple[int, int]],
    inbound_deltas: dict[int, tuple[int, int]],
) -> list[int]:
    now_ts = int(time.time())
    newly_disabled: list[int] = []
    db = await connect()
    try:
        for email, (up, down) in user_deltas.items():
            if up or down:
                await db.execute(
                    "UPDATE clients SET up = up + ?, down = down + ? WHERE email = ?",
                    (up, down, email),
                )

        for inbound_id, (up, down) in inbound_deltas.items():
            if up or down:
                await db.execute(
                    "UPDATE inbounds SET up = up + ?, down = down + ? WHERE id = ?",
                    (up, down, inbound_id),
                )

        cur = await db.execute(
            "SELECT id, limit_gb, expiry_ts, up, down FROM clients WHERE enabled = 1"
        )
        for row in await cur.fetchall():
            over_limit = row["limit_gb"] > 0 and (row["up"] + row["down"]) >= row["limit_gb"] * (1024 ** 3)
            expired = row["expiry_ts"] > 0 and row["expiry_ts"] <= now_ts
            if over_limit or expired:
                await db.execute("UPDATE clients SET enabled = 0 WHERE id = ?", (row["id"],))
                newly_disabled.append(row["id"])

        await db.commit()
        return newly_disabled
    finally:
        await db.close()


def create_sqlite_backup_file() -> Path:
    tmp = tempfile.NamedTemporaryFile(prefix="mrlv-backup-", suffix=".db", delete=False)
    tmp.close()
    src = sqlite3.connect(str(config.DB_PATH))
    dst = sqlite3.connect(tmp.name)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return Path(tmp.name)
