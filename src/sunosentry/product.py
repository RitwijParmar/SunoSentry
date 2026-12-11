"""Caller and dispatcher entry points for the interactive SunoSentry application."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .dispatch_store import CallError, CallStore
from .intake import MODEL_IDS, Intake


class Command(BaseModel):
    request_id: str = Field(min_length=12, max_length=60)
    version: int = Field(ge=0)


class Attempt(BaseModel):
    model: str
    duration_ms: int = Field(ge=0, le=600000)
    outcome: Literal["returned", "abstained", "failed"]


class Turn(Command):
    text: str = Field(min_length=1, max_length=800)
    issue_hint: Literal["water_leak", "no_heat", "locked_out", "clarify"] = "clarify"
    attempts: list[Attempt] = Field(default_factory=list, max_length=8)


class Confirmation(Command):
    draft_id: str = Field(min_length=10, max_length=64)


def create_app(path=None, transport=None, wait_seconds=90):
    root = Path(os.getenv("APP_ROOT", Path.cwd()))
    store = CallStore(Path(path or os.getenv("SUNOSENTRY_DB", ".data/calls.sqlite3")), wait_seconds)
    intake = Intake(store, transport)
    @asynccontextmanager
    async def lifespan(app):
        async def maintain_queue():
            while True:
                await asyncio.to_thread(store.maintain)
                await asyncio.sleep(5)

        task = asyncio.create_task(maintain_queue())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app = FastAPI(title="SunoSentry", version="1.0", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.mount("/app", StaticFiles(directory=root / "web"), name="frontend")
    peers: dict[str, dict[str, WebSocket]] = defaultdict(dict)
    media_ready: dict[str, set[str]] = defaultdict(set)
    attempts_by_ip: dict[str, deque] = {}

    def token(header):
        if len(header) > 120 or not header.startswith("Bearer "):
            raise CallError(401, "Open a valid call link first.")
        return header.removeprefix("Bearer ")

    @app.exception_handler(CallError)
    async def call_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.get("/")
    @app.get("/desk")
    @app.get("/dispatch")
    def page():
        return FileResponse(root / "web" / "product.html", headers={"Referrer-Policy": "no-referrer"})

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "sunosentry", "version": "1.0"}

    @app.post("/v1/calls", status_code=201)
    async def start(request: Request):
        key = hashlib.sha256((request.client.host if request.client else "unknown").encode()).hexdigest()
        now = time.monotonic()
        for client in tuple(attempts_by_ip):
            if now - attempts_by_ip[client][-1] > 60:
                del attempts_by_ip[client]
        times = attempts_by_ip.setdefault(key, deque())
        while times and now - times[0] > 60:
            times.popleft()
        if len(times) >= 20:
            raise CallError(429, "Please wait before starting another call.")
        times.append(now)
        return await asyncio.to_thread(store.create)

    @app.get("/v1/calls/{call_id}")
    def state(call_id: str, authorization: str = Header("")):
        return store.state(call_id, token(authorization))

    @app.post("/v1/calls/{call_id}/turns")
    def turn(call_id: str, body: Turn, authorization: str = Header("")):
        if any(a.model not in MODEL_IDS for a in body.attempts):
            raise CallError(422, "Unknown model in the browser timing report.")
        return intake.turn(call_id, token(authorization), body)

    @app.post("/v1/calls/{call_id}/confirm")
    def confirm(call_id: str, body: Confirmation, authorization: str = Header("")):
        return intake.confirm(call_id, token(authorization), body)

    @app.post("/v1/calls/{call_id}/dispatcher/{action}")
    def operate(call_id: str, action: Literal["accept", "decline"], authorization: str = Header("")):
        return store.operator(call_id, token(authorization), action)

    @app.websocket("/v1/calls/{call_id}/media")
    async def media(ws: WebSocket, call_id: str):
        origin = ws.headers.get("origin", "")
        host = ws.headers.get("host", "")
        allowed_origins = {f"https://{host}", f"http://{host}"}
        space_host = os.getenv("SPACE_HOST")
        if space_host:
            allowed_origins.add(f"https://{space_host}")
        if origin and origin not in allowed_origins:
            await ws.close(1008)
            return
        await ws.accept()
        role = None
        call_token = ""
        try:
            call_token = await asyncio.wait_for(ws.receive_text(), timeout=5)
            snapshot = await asyncio.to_thread(store.state, call_id, token(f"Bearer {call_token}"))
            if snapshot["status"] not in {"accepted", "connected"}:
                await ws.close(1008)
                return
            role = snapshot["role"]
            if role in peers[call_id]:
                await ws.close(1008)
                return
            peers[call_id][role] = ws
            remote_role = "dispatcher" if role == "caller" else "caller"
            remote = peers[call_id].get(remote_role)
            if remote is not None:
                await remote.send_json({"type": "pair"})
                await ws.send_json({"type": "pair"})
            until = time.monotonic() + 900
            while time.monotonic() < until:
                raw = await asyncio.wait_for(ws.receive_text(), timeout=max(.1, until - time.monotonic()))
                if len(raw) > 32_000:
                    await ws.close(1009)
                    return
                signal = json.loads(raw)
                kind = signal.get("type") if isinstance(signal, dict) else None
                if kind == "media_ready":
                    if remote_role not in peers[call_id]:
                        continue
                    media_ready[call_id].add(role)
                    if len(media_ready[call_id]) == 2:
                        await asyncio.to_thread(store.connection, call_id, call_token, True)
                elif kind in {"offer", "answer", "ice"}:
                    remote = peers[call_id].get(remote_role)
                    if remote is not None:
                        await remote.send_json({"type": kind, "payload": signal.get("payload")})
        except (WebSocketDisconnect, CallError, ValueError, asyncio.TimeoutError, RuntimeError, OSError):  # noqa: UP041
            pass
        finally:
            if role and peers.get(call_id, {}).get(role) is ws:
                del peers[call_id][role]
                media_ready[call_id].clear()
                for remote in peers[call_id].values():
                    try:
                        await remote.send_json({"type": "peer_left"})
                    except (RuntimeError, WebSocketDisconnect, OSError):
                        pass
                if not peers[call_id]:
                    peers.pop(call_id, None)
                    media_ready.pop(call_id, None)
                try:
                    await asyncio.to_thread(store.connection, call_id, call_token, False)
                except CallError:
                    pass
            try:
                await ws.close()
            except (RuntimeError, OSError):
                pass

    return app
