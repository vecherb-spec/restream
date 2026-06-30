"""
Backend API для SRS Restream Service.
Управляет до 30 клиентами и динамическим форвардом на внешние RTMP-площадки.
"""

import json
import logging
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("restream")

CLIENTS_FILE = Path(os.getenv("CLIENTS_FILE", "/data/clients.json"))
MAX_CLIENTS = int(os.getenv("MAX_CLIENTS", "30"))


class Settings(BaseSettings):
    admin_token: str = Field(default="change-me-in-production")


settings = Settings()
app = FastAPI(title="SRS Restream Backend", version="1.0.0")

_lock = threading.Lock()
_active_streams: dict[str, dict[str, Any]] = {}


class Destination(BaseModel):
    name: str
    url: str


class Client(BaseModel):
    id: str
    name: str
    stream_key: str
    enabled: bool = True
    destinations: list[Destination] = []


class ClientCreate(BaseModel):
    name: str
    destinations: list[Destination] = []


class ClientUpdate(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    destinations: list[Destination] | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _generate_stream_key() -> str:
    return secrets.token_urlsafe(16)


def _load_clients() -> list[dict]:
    if not CLIENTS_FILE.exists():
        return []
    with open(CLIENTS_FILE, encoding="utf-8") as f:
        return json.load(f)


def _save_clients(clients: list[dict]) -> None:
    CLIENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CLIENTS_FILE, "w", encoding="utf-8") as f:
        json.dump(clients, f, ensure_ascii=False, indent=2)


def _find_client_by_key(stream_key: str) -> dict | None:
    for client in _load_clients():
        if client.get("stream_key") == stream_key and client.get("enabled", True):
            return client
    return None


def _find_client_by_id(client_id: str) -> dict | None:
    for client in _load_clients():
        if client.get("id") == client_id:
            return client
    return None


def _verify_admin(token: str | None) -> None:
    if not token or token != settings.admin_token:
        raise HTTPException(status_code=401, detail="Invalid admin token")


# --- SRS HTTP Hooks ---


@app.post("/api/v1/on_publish")
async def on_publish(payload: dict) -> dict:
    """SRS hook: проверка stream key при начале публикации."""
    stream_key = payload.get("stream", "")
    client = _find_client_by_key(stream_key)

    if not client:
        logger.warning("Rejected publish: unknown stream key %s", stream_key)
        return {"code": 1, "msg": "Invalid stream key"}

    with _lock:
        _active_streams[stream_key] = {
            "client_id": client["id"],
            "client_name": client["name"],
            "started_at": _now_iso(),
            "ip": payload.get("ip", ""),
        }

    logger.info("Publish started: client=%s stream=%s", client["name"], stream_key)
    return {"code": 0}


@app.post("/api/v1/on_unpublish")
async def on_unpublish(payload: dict) -> dict:
    """SRS hook: очистка при остановке публикации."""
    stream_key = payload.get("stream", "")
    with _lock:
        _active_streams.pop(stream_key, None)
    logger.info("Publish stopped: stream=%s", stream_key)
    return {"code": 0}


@app.post("/api/v1/forward")
async def on_forward(payload: dict) -> dict:
    """SRS hook: возвращает список RTMP URL для рестрима."""
    stream_key = payload.get("stream", "")
    client = _find_client_by_key(stream_key)

    if not client:
        return {"code": 0, "data": {"urls": []}}

    urls = [d["url"] for d in client.get("destinations", []) if d.get("url")]
    logger.info(
        "Forward %d destinations for client=%s stream=%s",
        len(urls),
        client["name"],
        stream_key,
    )
    return {"code": 0, "data": {"urls": urls}}


# --- Admin API ---


@app.get("/api/v1/health")
async def health() -> dict:
    return {"status": "ok", "max_clients": MAX_CLIENTS}


@app.get("/api/v1/clients")
async def list_clients(admin_token: str | None = None) -> dict:
    _verify_admin(admin_token)
    clients = _load_clients()
    return {
        "total": len(clients),
        "max_clients": MAX_CLIENTS,
        "active_streams": len(_active_streams),
        "clients": clients,
    }


@app.post("/api/v1/clients")
async def create_client(body: ClientCreate, admin_token: str | None = None) -> dict:
    _verify_admin(admin_token)

    with _lock:
        clients = _load_clients()
        if len(clients) >= MAX_CLIENTS:
            raise HTTPException(
                status_code=400,
                detail=f"Maximum {MAX_CLIENTS} clients reached",
            )

        client = {
            "id": secrets.token_hex(4),
            "name": body.name,
            "stream_key": _generate_stream_key(),
            "enabled": True,
            "destinations": [d.model_dump() for d in body.destinations],
            "created_at": _now_iso(),
        }
        clients.append(client)
        _save_clients(clients)

    return {"client": client}


@app.get("/api/v1/clients/{client_id}")
async def get_client(client_id: str, admin_token: str | None = None) -> dict:
    _verify_admin(admin_token)
    client = _find_client_by_id(client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    return {"client": client}


@app.put("/api/v1/clients/{client_id}")
async def update_client(
    client_id: str, body: ClientUpdate, admin_token: str | None = None
) -> dict:
    _verify_admin(admin_token)

    with _lock:
        clients = _load_clients()
        for i, client in enumerate(clients):
            if client["id"] != client_id:
                continue
            if body.name is not None:
                client["name"] = body.name
            if body.enabled is not None:
                client["enabled"] = body.enabled
            if body.destinations is not None:
                client["destinations"] = [d.model_dump() for d in body.destinations]
            client["updated_at"] = _now_iso()
            clients[i] = client
            _save_clients(clients)
            return {"client": client}

    raise HTTPException(status_code=404, detail="Client not found")


@app.delete("/api/v1/clients/{client_id}")
async def delete_client(client_id: str, admin_token: str | None = None) -> dict:
    _verify_admin(admin_token)

    with _lock:
        clients = _load_clients()
        new_clients = [c for c in clients if c["id"] != client_id]
        if len(new_clients) == len(clients):
            raise HTTPException(status_code=404, detail="Client not found")
        _save_clients(new_clients)

    return {"deleted": client_id}


@app.post("/api/v1/clients/{client_id}/regenerate-key")
async def regenerate_key(client_id: str, admin_token: str | None = None) -> dict:
    _verify_admin(admin_token)

    with _lock:
        clients = _load_clients()
        for i, client in enumerate(clients):
            if client["id"] != client_id:
                continue
            client["stream_key"] = _generate_stream_key()
            client["updated_at"] = _now_iso()
            clients[i] = client
            _save_clients(clients)
            return {"client": client}

    raise HTTPException(status_code=404, detail="Client not found")


@app.get("/api/v1/status")
async def status(admin_token: str | None = None) -> dict:
    _verify_admin(admin_token)
    clients = _load_clients()
    return {
        "total_clients": len(clients),
        "max_clients": MAX_CLIENTS,
        "active_streams": _active_streams,
    }
