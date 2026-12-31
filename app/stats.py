import json
import re
import subprocess
from typing import Any

from app import config, database, xray_manager

USER_STAT_RE = re.compile(r"^user>>>(.+?)>>>traffic>>>(uplink|downlink)$")
INBOUND_STAT_RE = re.compile(r"^inbound>>>inbound-(\d+)>>>traffic>>>(uplink|downlink)$")


def parse_stats_json(raw_json: str) -> tuple[dict[str, tuple[int, int]], dict[int, tuple[int, int]]]:
    if not raw_json.strip():
        return {}, {}
    data: dict[str, Any] = json.loads(raw_json)
    user_deltas: dict[str, list[int]] = {}
    inbound_deltas: dict[int, list[int]] = {}

    for item in data.get("stat") or []:
        name = item.get("name", "")
        val = int(item.get("value", 0) or 0)
        if val <= 0:
            continue

        m_user = USER_STAT_RE.match(name)
        if m_user:
            email, direction = m_user.group(1), m_user.group(2)
            entry = user_deltas.setdefault(email, [0, 0])
            entry[0 if direction == "uplink" else 1] += val
            continue

        m_ib = INBOUND_STAT_RE.match(name)
        if m_ib:
            ib_id, direction = int(m_ib.group(1)), m_ib.group(2)
            entry = inbound_deltas.setdefault(ib_id, [0, 0])
            entry[0 if direction == "uplink" else 1] += val

    return (
        {k: (v[0], v[1]) for k, v in user_deltas.items()},
        {k: (v[0], v[1]) for k, v in inbound_deltas.items()},
    )


def query_xray_stats(reset: bool = True) -> tuple[dict[str, tuple[int, int]], dict[int, tuple[int, int]]]:
    if not xray_manager.xray_available() or not xray_manager.is_xray_running():
        return {}, {}
    cmd = [
        str(config.XRAY_BIN),
        "api",
        "statsquery",
        f"--server=127.0.0.1:{config.XRAY_API_PORT}",
    ]
    if reset:
        cmd.append("-reset")
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if res.returncode != 0 or not res.stdout.strip():
            return {}, {}
        return parse_stats_json(res.stdout)
    except Exception:
        return {}, {}


async def sync_traffic_once() -> int:
    user_deltas, inbound_deltas = query_xray_stats(reset=True)
    newly_disabled = await database.add_traffic_deltas(user_deltas, inbound_deltas)
    if newly_disabled:
        inbounds = await database.list_inbounds(include_clients=True)
        xray_manager.apply_and_restart(inbounds, restart=True)
    return len(newly_disabled)
