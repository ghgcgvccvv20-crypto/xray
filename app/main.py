import asyncio
import io
import secrets
import uuid as uuid_lib
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import __version__, auth, config, database, stats, system_info, xray_manager

TEMPLATES_DIR = config.APP_DIR / "templates"
STATIC_DIR = config.APP_DIR / "static"


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class InboundPayload(BaseModel):
    remark: str = Field(..., min_length=1, max_length=80)
    listen: str = Field(default="0.0.0.0", max_length=64)
    port: int = Field(..., ge=1, le=65535)
    network: str = Field(default="tcp")
    security: str = Field(default="reality")
    dest: str = Field(default="www.microsoft.com:443", max_length=128)
    server_names: list[str] = Field(default_factory=lambda: ["www.microsoft.com"])
    private_key: str = Field(default="", max_length=256)
    public_key: str = Field(default="", max_length=256)
    short_ids: list[str] = Field(default_factory=list)
    grpc_service_name: str = Field(default="mrlv-grpc", max_length=128)
    ws_path: str = Field(default="/", max_length=128)
    ws_host: str = Field(default="", max_length=128)
    tls_cert_path: str = Field(default="", max_length=256)
    tls_key_path: str = Field(default="", max_length=256)
    fingerprint: str = Field(default="chrome", max_length=32)
    sniffing_enabled: bool = True
    enabled: bool = True


class ClientPayload(BaseModel):
    email: str = Field(..., min_length=1, max_length=64)
    uuid: Optional[str] = None
    flow: str = Field(default="", max_length=64)
    enabled: bool = True
    limit_gb: float = Field(default=0, ge=0)
    expiry_ts: int = Field(default=0, ge=0)


class SettingsPayload(BaseModel):
    public_host: str = Field(default="", max_length=128)


class ChangePasswordPayload(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_username: Optional[str] = Field(default=None, min_length=1, max_length=64)
    new_password: str = Field(..., min_length=6, max_length=256)


def _validate_inbound_rules(payload: InboundPayload) -> None:
    if payload.network not in {"tcp", "grpc", "ws"}:
        raise HTTPException(status_code=400, detail="Поддерживаются сети: tcp, grpc, ws")
    if payload.security not in {"reality", "tls", "none"}:
        raise HTTPException(status_code=400, detail="Поддерживается защита: reality, tls, none")
    if payload.port in {config.PANEL_PORT, config.XRAY_API_PORT}:
        raise HTTPException(
            status_code=400,
            detail=f"Порт {payload.port} занят самой панелью или Xray API",
        )
    if payload.security == "reality" and (not payload.private_key or not payload.public_key):
        raise HTTPException(
            status_code=400,
            detail="Для Reality укажите или сгенерируйте ключи x25519",
        )
    if payload.security == "reality" and not [s for s in payload.server_names if s.strip()]:
        raise HTTPException(status_code=400, detail="Укажите хотя бы один SNI (server_names)")


async def _stats_worker() -> None:
    while True:
        await asyncio.sleep(max(10, config.STATS_SYNC_INTERVAL))
        try:
            await stats.sync_traffic_once()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    secret_key, generated_pw = await database.init_db()
    auth.set_secret_key(secret_key)

    if generated_pw:
        print("=" * 60)
        print("  mrlv panel initialized!")
        print(f"  Default admin username : {config.ADMIN_USER}")
        print(f"  Default admin password : {generated_pw}")
        print("  Save it and change it inside Settings after login.")
        print("=" * 60)

    if not config.XRAY_CONFIG_PATH.exists():
        inbounds = await database.list_inbounds(include_clients=True)
        xray_manager.apply_and_restart(inbounds, restart=(config.SERVICE_MODE == "process"))
    elif config.SERVICE_MODE == "process" and xray_manager.xray_available():
        xray_manager.start_xray()

    task = asyncio.create_task(_stats_worker())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if config.SERVICE_MODE == "process":
            xray_manager.stop_xray()


app = FastAPI(title="mrlv Xray Panel", version=__version__, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


async def _effective_public_host() -> str:
    host = (await database.get_setting("public_host", "")).strip()
    if host:
        return host
    if config.PUBLIC_HOST:
        return config.PUBLIC_HOST
    detected = system_info.detect_public_ip()
    if detected:
        await database.set_setting("public_host", detected)
    return detected


async def _sync_and_apply() -> tuple[bool, str]:
    await stats.sync_traffic_once()
    inbounds = await database.list_inbounds(include_clients=True)
    return xray_manager.apply_and_restart(inbounds, restart=True)


@app.get("/", response_class=HTMLResponse)
async def index_page(request: Request):
    session = auth.get_current_session(request)
    if not session:
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={"username": session["sub"], "version": __version__},
    )


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if auth.get_current_session(request):
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"version": __version__},
    )


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": __version__, "xray_running": xray_manager.is_xray_running()}


@app.post("/api/auth/login")
async def api_login(payload: LoginRequest, response: Response):
    user = await database.get_user_by_username(payload.username.strip())
    if not user or not auth.verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный логин или пароль")

    token = auth.create_session_token(user["id"], user["username"])
    response.set_cookie(
        key=config.COOKIE_NAME,
        value=token,
        max_age=config.SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/",
    )
    return {"ok": True, "username": user["username"]}


@app.post("/api/auth/logout")
async def api_logout(response: Response):
    response.delete_cookie(key=config.COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/system/status")
async def api_system_status(_session: dict = Depends(auth.require_auth)):
    metrics = system_info.get_system_metrics()
    inbounds = await database.list_inbounds(include_clients=True)
    total_up = sum(ib["up"] for ib in inbounds)
    total_down = sum(ib["down"] for ib in inbounds)
    total_clients = sum(len(ib["clients"]) for ib in inbounds)
    active_clients = sum(1 for ib in inbounds for c in ib["clients"] if c["enabled"])
    metrics.update(
        {
            "total_up": total_up,
            "total_down": total_down,
            "inbounds_count": len(inbounds),
            "clients_count": total_clients,
            "active_clients": active_clients,
            "public_host": await database.get_setting("public_host", ""),
            "service_mode": config.SERVICE_MODE,
        }
    )
    return metrics


@app.post("/api/xray/{action}")
async def api_xray_action(action: str, _session: dict = Depends(auth.require_auth)):
    if action == "start":
        ok, msg = xray_manager.start_xray()
    elif action == "stop":
        await stats.sync_traffic_once()
        ok, msg = xray_manager.stop_xray()
    elif action == "restart":
        ok, msg = await _sync_and_apply()
    elif action == "sync-stats":
        disabled_cnt = await stats.sync_traffic_once()
        ok, msg = True, f"Статистика обновлена (отключено по лимитам: {disabled_cnt})"
    else:
        raise HTTPException(status_code=400, detail="Неизвестное действие")

    if not ok:
        raise HTTPException(status_code=500, detail=msg)
    return {"ok": True, "message": msg, "xray_running": xray_manager.is_xray_running()}


@app.get("/api/xray/generate-reality-keys")
async def api_generate_reality_keys(_session: dict = Depends(auth.require_auth)):
    try:
        return xray_manager.generate_reality_keys()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка генерации ключей: {exc}")


@app.get("/api/inbounds")
async def api_list_inbounds(_session: dict = Depends(auth.require_auth)):
    public_host = await _effective_public_host()
    inbounds = await database.list_inbounds(include_clients=True)
    for ib in inbounds:
        for c in ib["clients"]:
            c["vless_link"] = xray_manager.build_vless_link(ib, c, public_host)
    return {"inbounds": inbounds, "public_host": public_host}


@app.post("/api/inbounds", status_code=201)
async def api_create_inbound(payload: InboundPayload, _session: dict = Depends(auth.require_auth)):
    _validate_inbound_rules(payload)
    data = payload.model_dump()
    data["server_names"] = [s.strip() for s in data["server_names"] if s.strip()]
    data["short_ids"] = [s.strip() for s in data["short_ids"] if s.strip()]
    if data["security"] == "reality" and not data["short_ids"]:
        data["short_ids"] = [secrets.token_hex(4)]

    try:
        created = await database.create_inbound(data)
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail=f"Порт {payload.port} уже используется")
        raise HTTPException(status_code=500, detail=str(exc))

    ok, msg = await _sync_and_apply()
    if not ok:
        await database.delete_inbound(created["id"])
        raise HTTPException(status_code=500, detail=f"Ошибка Xray config: {msg}")
    return {"inbound": created, "message": msg}


@app.put("/api/inbounds/{inbound_id}")
async def api_update_inbound(
    inbound_id: int,
    payload: InboundPayload,
    _session: dict = Depends(auth.require_auth),
):
    _validate_inbound_rules(payload)
    existing = await database.get_inbound(inbound_id, include_clients=False)
    if not existing:
        raise HTTPException(status_code=404, detail="Подключение не найдено")

    data = payload.model_dump()
    data["server_names"] = [s.strip() for s in data["server_names"] if s.strip()]
    data["short_ids"] = [s.strip() for s in data["short_ids"] if s.strip()]
    if data["security"] == "reality" and not data["short_ids"]:
        data["short_ids"] = [secrets.token_hex(4)]

    try:
        updated = await database.update_inbound(inbound_id, data)
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail=f"Порт {payload.port} уже используется")
        raise HTTPException(status_code=500, detail=str(exc))

    ok, msg = await _sync_and_apply()
    if not ok:
        await database.update_inbound(inbound_id, existing)
        raise HTTPException(status_code=500, detail=f"Ошибка применения Xray config (изменения отменены): {msg}")
    return {"inbound": updated, "message": msg}


@app.post("/api/inbounds/{inbound_id}/toggle")
async def api_toggle_inbound(inbound_id: int, _session: dict = Depends(auth.require_auth)):
    existing = await database.get_inbound(inbound_id, include_clients=False)
    if not existing:
        raise HTTPException(status_code=404, detail="Подключение не найдено")
    updated = await database.update_inbound(inbound_id, {"enabled": not existing["enabled"]})
    ok, msg = await _sync_and_apply()
    if not ok:
        await database.update_inbound(inbound_id, {"enabled": existing["enabled"]})
        raise HTTPException(status_code=500, detail=msg)
    return {"inbound": updated, "message": msg}


@app.delete("/api/inbounds/{inbound_id}")
async def api_delete_inbound(inbound_id: int, _session: dict = Depends(auth.require_auth)):
    deleted = await database.delete_inbound(inbound_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Подключение не найдено")
    ok, msg = await _sync_and_apply()
    return {"ok": True, "xray_applied": ok, "message": msg}


@app.post("/api/inbounds/{inbound_id}/clients", status_code=201)
async def api_create_client(
    inbound_id: int,
    payload: ClientPayload,
    _session: dict = Depends(auth.require_auth),
):
    ib = await database.get_inbound(inbound_id, include_clients=False)
    if not ib:
        raise HTTPException(status_code=404, detail="Подключение не найдено")

    client_uuid = (payload.uuid or "").strip() or str(uuid_lib.uuid4())
    try:
        uuid_lib.UUID(client_uuid)
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректный формат UUID")

    flow = payload.flow.strip()
    if not flow and ib["network"] == "tcp" and ib["security"] in {"reality", "tls"}:
        flow = "xtls-rprx-vision"

    try:
        created = await database.create_client(
            {
                "inbound_id": inbound_id,
                "email": payload.email.strip(),
                "uuid": client_uuid,
                "flow": flow,
                "enabled": payload.enabled,
                "limit_gb": payload.limit_gb,
                "expiry_ts": payload.expiry_ts,
            }
        )
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="Клиент с таким именем (email) уже существует")
        raise HTTPException(status_code=500, detail=str(exc))

    ok, msg = await _sync_and_apply()
    if not ok:
        await database.delete_client(created["id"])
        raise HTTPException(status_code=500, detail=f"Ошибка применения Xray config: {msg}")

    public_host = await _effective_public_host()
    created["vless_link"] = xray_manager.build_vless_link(ib, created, public_host)
    return {"client": created, "message": msg}


@app.post("/api/clients/{client_id}/toggle")
async def api_toggle_client(client_id: int, _session: dict = Depends(auth.require_auth)):
    c = await database.get_client(client_id)
    if not c:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    updated = await database.update_client(client_id, {"enabled": not c["enabled"]})
    ok, msg = await _sync_and_apply()
    if not ok:
        await database.update_client(client_id, {"enabled": c["enabled"]})
        raise HTTPException(status_code=500, detail=msg)
    return {"client": updated, "message": msg}


@app.post("/api/clients/{client_id}/reset-traffic")
async def api_reset_client_traffic(client_id: int, _session: dict = Depends(auth.require_auth)):
    updated = await database.reset_client_traffic(client_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    return {"client": updated}


@app.delete("/api/clients/{client_id}")
async def api_delete_client(client_id: int, _session: dict = Depends(auth.require_auth)):
    deleted = await database.delete_client(client_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    ok, msg = await _sync_and_apply()
    return {"ok": True, "xray_applied": ok, "message": msg}


@app.get("/api/clients/{client_id}/qr")
async def api_client_qr(client_id: int, _session: dict = Depends(auth.require_auth)):
    c = await database.get_client(client_id)
    if not c:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    ib = await database.get_inbound(c["inbound_id"], include_clients=False)
    if not ib:
        raise HTTPException(status_code=404, detail="Подключение не найдено")

    public_host = await _effective_public_host()
    link = xray_manager.build_vless_link(ib, c, public_host)

    try:
        import qrcode
        import qrcode.image.svg

        img = qrcode.make(link, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        buf = io.BytesIO()
        img.save(buf)
        return Response(content=buf.getvalue(), media_type="image/svg+xml")
    except ImportError:
        raise HTTPException(
            status_code=503,
            detail="Пакет qrcode не установлен. Выполните: pip install qrcode",
        )


@app.get("/api/settings")
async def api_get_settings(_session: dict = Depends(auth.require_auth)):
    return {"public_host": await database.get_setting("public_host", "")}


@app.put("/api/settings")
async def api_update_settings(payload: SettingsPayload, _session: dict = Depends(auth.require_auth)):
    await database.set_setting("public_host", payload.public_host.strip())
    return {"ok": True, "public_host": payload.public_host.strip()}


@app.post("/api/settings/password")
async def api_change_password(
    payload: ChangePasswordPayload,
    response: Response,
    session: dict = Depends(auth.require_auth),
):
    user = await database.get_user_by_username(session["sub"])
    if not user or not auth.verify_password(payload.current_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Текущий пароль указан неверно")

    new_username = (payload.new_username or user["username"]).strip()
    new_hash = auth.hash_password(payload.new_password)
    try:
        await database.update_user_credentials(user["id"], new_username, new_hash)
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="Такой логин уже занят")
        raise HTTPException(status_code=500, detail=str(exc))

    token = auth.create_session_token(user["id"], new_username)
    response.set_cookie(
        key=config.COOKIE_NAME,
        value=token,
        max_age=config.SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/",
    )
    return {"ok": True, "username": new_username}


@app.get("/api/backup/db")
async def api_backup_db(background_tasks: BackgroundTasks, _session: dict = Depends(auth.require_auth)):
    backup_path = database.create_sqlite_backup_file()
    background_tasks.add_task(lambda p: Path(p).unlink(missing_ok=True), str(backup_path))
    return FileResponse(
        path=str(backup_path),
        filename="mrlv-backup.db",
        media_type="application/octet-stream",
    )


@app.get("/api/backup/config")
async def api_backup_config(_session: dict = Depends(auth.require_auth)):
    inbounds = await database.list_inbounds(include_clients=True)
    cfg = xray_manager.build_xray_config(inbounds)
    return JSONResponse(
        content=cfg,
        headers={"Content-Disposition": 'attachment; filename="xray-config.json"'},
    )
