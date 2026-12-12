"""Call-scoped media credentials; never return the signing key or accept arbitrary room names."""

import asyncio
import base64
import hashlib
import hmac
import os
import time
from datetime import timedelta
from typing import Literal

from fastapi import Header, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .dispatch_store import CallError
from .voice import Listening, speak


class AudioReport(BaseModel):
    attempt: str = Field(min_length=20, max_length=64)
    samples: int = Field(ge=0, le=1_000_000)
    rms: float = Field(ge=0, le=1)
    connected: bool = True


class BrowserTiming(BaseModel):
    kind: Literal["first_playback", "barge_in", "asr_final"]
    duration_ms: int = Field(ge=0, le=120_000)
    version: int = Field(ge=0)


def same_origin(ws):
    host = ws.headers.get("host", "")
    origin = ws.headers.get("origin")
    return not origin or origin in {
        f"https://{host}",
        f"http://{host}",
        "https://" + os.getenv("SPACE_HOST", host),
    }


def room_info(state):
    room = state["attempt"]
    role = state["role"]
    if os.getenv("LIVEKIT_URL"):
        from livekit import api

        grants = api.VideoGrants(
            room_join=True,
            room=room,
            can_publish_sources=["microphone"],
            can_publish_data=False,
            can_subscribe=True,
        )
        jwt = (
            api.AccessToken()
            .with_identity(role)
            .with_ttl(timedelta(seconds=90))
            .with_grants(grants)
            .to_jwt()
        )
        return {
            "provider": "livekit",
            "url": os.environ["LIVEKIT_URL"],
            "token": jwt,
            "attempt": room,
        }
    servers = []
    if os.getenv("SUNOSENTRY_TURN_URL"):
        username = f"{int(time.time()) + 1200}:{room}:{role}"
        credential = base64.b64encode(
            hmac.digest(
                os.environ["SUNOSENTRY_TURN_SECRET"].encode(), username.encode(), hashlib.sha1
            )
        ).decode()
        servers.append(
            {
                "urls": os.environ["SUNOSENTRY_TURN_URL"],
                "username": username,
                "credential": credential,
            }
        )
    return {"provider": "direct", "iceServers": servers, "attempt": room}


def register(app, store, token):
    enabled = os.getenv("SUNOSENTRY_VOICE", "on") != "off"
    active = set()

    @app.post("/v1/calls/{call_id}/room")
    def room(call_id: str, authorization: str = Header("")):
        state = store.state(call_id, token(authorization))
        if state["status"] not in {"accepted", "connected"}:
            raise CallError(409, "Wait for an operator to accept.")
        return room_info(state)

    @app.post("/v1/calls/{call_id}/audio")
    def report(call_id: str, body: AudioReport, authorization: str = Header("")):
        return store.connection(call_id, token(authorization), body.connected, body.attempt, body)

    @app.post("/v1/calls/{call_id}/timing")
    def timing(call_id: str, body: BrowserTiming, authorization: str = Header("")):
        with store.write() as db:
            state, role = store.load(db, call_id, token(authorization))
            if (
                role != "caller"
                or body.version > state["version"]
                or state["version"] - body.version > 3
            ):
                raise CallError(409, "Invalid timing source.")
            if db.execute(
                "INSERT INTO requests VALUES (?,?,?) ON CONFLICT DO NOTHING",
                (call_id, f"metric:{body.kind}:{body.version}", "reported"),
            ).rowcount:
                store.event(
                    db,
                    call_id,
                    "voice." + body.kind,
                    version=body.version,
                    duration_ms=body.duration_ms,
                    source="browser-reported",
                )
        return {"ok": True}

    @app.get("/v1/calls/{call_id}/speech")
    def speech(
        call_id: str,
        version: int,
        authorization: str = Header(""),
        part: Literal["lead", "rest", "all"] = "all",
    ):
        state = store.state(call_id, token(authorization))
        if state["role"] == "caller" and state["version"] > version and part != "all":
            return Response(status_code=204)
        if (
            state["role"] != "caller"
            or state["version"] != version
            or state["status"] not in {"intake", "draft", "queued"}
        ):
            raise CallError(409, "Speech is not available for that turn.")
        if not enabled:
            raise CallError(503, "Voice is disabled.")
        text = state["turns"][-1]["text"]
        lead, _, rest = text.partition(". ")
        if part == "rest" and not rest:
            return Response(status_code=204)
        voice = state.get("profile", {}).get("voice", "af_heart")
        audio = speak(
            (lead + "." if rest else text) if part == "lead" else rest if part == "rest" else text,
            voice,
        )
        # Synthesis can finish after a caller correction or human takeover.
        if store.state(call_id, token(authorization))["version"] != version:
            return Response(status_code=204)
        return Response(
            audio,
            media_type="audio/wav",
            headers={"Cache-Control": "no-store"},
        )

    @app.websocket("/v1/calls/{call_id}/listen")
    async def listen(ws: WebSocket, call_id: str):
        if not enabled or not same_origin(ws):
            await ws.close(1008)
            return
        await ws.accept()
        reserved = False
        try:
            secret = await asyncio.wait_for(ws.receive_text(), timeout=5)
            state = await asyncio.to_thread(store.state, call_id, token("Bearer " + secret))
            if state["role"] != "caller" or state["status"] not in {"intake", "draft"}:
                return
            if len(active) >= 8 or call_id in active:
                await ws.send_json({"type": "busy"})
                return
            active.add(call_id)
            reserved = True
            listener = await asyncio.to_thread(Listening)
            await ws.send_json({"type": "ready"})
            start = check = time.monotonic()
            size = 0
            while time.monotonic() - start < 600:
                chunk = await asyncio.wait_for(ws.receive_bytes(), timeout=25)
                size += len(chunk)
                now = time.monotonic()
                if not 0 < len(chunk) <= 6400 or len(chunk) % 2 or size > (now - start + 3) * 32000:
                    return
                if now - check >= 2:
                    check = now
                    state = await asyncio.to_thread(store.state, call_id, secret)
                    if state["status"] not in {"intake", "draft"}:
                        return
                event = await asyncio.to_thread(listener.read, chunk)
                if event:
                    await ws.send_json(event)
        except (  # noqa: UP041
            CallError,
            WebSocketDisconnect,
            asyncio.TimeoutError,
            KeyError,
            RuntimeError,
            OSError,
        ):
            pass
        finally:
            if reserved:
                active.discard(call_id)
            try:
                await ws.close()
            except (RuntimeError, OSError):
                pass
