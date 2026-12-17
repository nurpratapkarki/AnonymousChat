import contextlib
import json
import math
import os
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.matchmaker import Matchmaker
from app.moderation import (
    ModerationStore,
    contains_blocked_term,
    contains_warning_term,
)
from app.ratelimit import SlidingWindowLimiter


# --------------------------------------------------
# Configuration
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
INDEX_FILE = STATIC_DIR / "landing.html"
CHAT_FILE = STATIC_DIR / "index.html"

MAX_TEXT = 2000

# Rejected messages tolerated per minute before the socket is closed.
STRIKE_RULES = ((5, 60.0),)

CLOSE_NORMAL = 1000
CLOSE_POLICY = 1008


# --------------------------------------------------
# Application
# --------------------------------------------------

app = FastAPI()

matchmaker = Matchmaker()
moderation_store = ModerationStore(
    os.environ.get("ANONCHAT_MODERATION_DB", "anonchat.sqlite3")
)
connections_by_ip: dict[str, set[WebSocket]] = {}


# --------------------------------------------------
# HTTP Routes
# --------------------------------------------------

@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(INDEX_FILE)


@app.get("/chat", include_in_schema=False)
async def chat() -> FileResponse:
    return FileResponse(CHAT_FILE)


@app.get("/api/stats")
async def stats() -> JSONResponse:
    return JSONResponse(
        matchmaker.stats(),
        headers={"Cache-Control": "no-store"},
    )


# --------------------------------------------------
# WebSocket Rate Limiting
# --------------------------------------------------

class ConnLimits:
    """Rate-limit state for one connection."""

    def __init__(self) -> None:
        self.strikes = SlidingWindowLimiter(STRIKE_RULES)


def _restriction_text(retry_after: int) -> str:
    if retry_after >= 24 * 60 * 60:
        duration = f"{math.ceil(retry_after / (24 * 60 * 60))} days"
    elif retry_after >= 60 * 60:
        duration = f"{math.ceil(retry_after / (60 * 60))} hours"
    elif retry_after >= 60:
        duration = f"{math.ceil(retry_after / 60)} minutes"
    else:
        duration = f"{retry_after} seconds"
    return f"You are temporarily blocked from chatting. Try again in about {duration}."


async def _send_restriction(
    ws: WebSocket,
    retry_after: int,
    frame: dict | None = None,
    delivered: bool = False,
) -> None:
    msg_id = frame.get("id") if frame else None
    await ws.send_json({
        "type": "system",
        "event": "restricted",
        "text": _restriction_text(retry_after),
        "retry_after": retry_after,
        "id": msg_id if isinstance(msg_id, int) else None,
        "delivered": delivered,
    })


async def _restrict_other_connections(
    ip: str,
    current: WebSocket,
    retry_after: int,
) -> None:
    for ws in tuple(connections_by_ip.get(ip, ())):
        if ws is current:
            continue
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await _send_restriction(ws, retry_after)
        await matchmaker.disconnect(ws)
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await ws.close(code=CLOSE_POLICY)


async def reject_message(
    ws: WebSocket,
    frame: dict,
    wait: float,
    limits: ConnLimits,
) -> int | None:
    """Tell the sender their message was dropped."""

    if limits.strikes.check():
        return CLOSE_POLICY

    msg_id = frame.get("id")

    await ws.send_json({
        "type": "system",
        "event": "rate_limited",
        "text": "Slow down. That message was not delivered.",
        "retry_after": round(wait, 1),
        "id": msg_id if isinstance(msg_id, int) else None,
    })

    return None


# --------------------------------------------------
# WebSocket Message Handling
# --------------------------------------------------

async def handle_frame(
    ws: WebSocket,
    raw: str,
    limits: ConnLimits,
    ip: str,
) -> int | None:
    """Process one client frame. Returns a close code when needed."""

    banned_until = moderation_store.active_ban_until(ip)
    if banned_until is not None:
        retry_after = max(1, math.ceil(banned_until - moderation_store.clock()))
        await _send_restriction(ws, retry_after)
        return CLOSE_POLICY

    try:
        frame = json.loads(raw)
        kind = frame["type"]

    except (ValueError, KeyError, TypeError):
        await ws.send_json({
            "type": "system",
            "event": "error",
            "text": "Bad frame.",
        })
        return None

    if kind == "msg":

        text = str(frame.get("text", "")).strip()[:MAX_TEXT]

        if text == "/exit":
            return CLOSE_NORMAL

        if text == "/next":
            await matchmaker.next_partner(ws)

        elif text:
            wait = moderation_store.check_message_rate_limit(ip)
            if wait:
                return await reject_message(
                    ws,
                    frame,
                    wait,
                    limits,
                )

            blocked = contains_blocked_term(text)
            warning_only = contains_warning_term(text)
            if blocked or warning_only:
                delivered = warning_only and not blocked
                violations, banned_until = moderation_store.record_violation(ip)
                if delivered:
                    await matchmaker.relay(ws, text)

                if banned_until is not None:
                    retry_after = max(
                        1,
                        math.ceil(banned_until - moderation_store.clock()),
                    )
                    await _send_restriction(
                        ws,
                        retry_after,
                        frame,
                        delivered=delivered,
                    )
                    await matchmaker.disconnect(ws)
                    await _restrict_other_connections(ip, ws, retry_after)
                    return CLOSE_POLICY

                msg_id = frame.get("id")
                await ws.send_json({
                    "type": "system",
                    "event": "moderation_warning",
                    "text": (
                        "Please keep messages respectful. "
                        + (
                            "This message was delivered. "
                            if delivered
                            else "This message was not delivered. "
                        )
                        + "Further violations may temporarily block you from chatting."
                    ),
                    "id": msg_id if isinstance(msg_id, int) else None,
                    "violations": violations,
                    "delivered": delivered,
                })
                return None

            await matchmaker.relay(ws, text)

    elif kind == "typing":
        await matchmaker.typing(ws)

    elif kind == "next":
        await matchmaker.next_partner(ws)

    elif kind == "exit":
        return CLOSE_NORMAL

    return None


# --------------------------------------------------
# WebSocket Endpoint
# --------------------------------------------------

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:

    await ws.accept()
    client = ws.client
    if client is None:
        await ws.send_json({
            "type": "system",
            "event": "error",
            "text": "Could not identify your connection address.",
        })
        await ws.close(code=1011)
        return

    ip = client.host
    banned_until = moderation_store.active_ban_until(ip)
    if banned_until is not None:
        retry_after = max(1, math.ceil(banned_until - moderation_store.clock()))
        await _send_restriction(ws, retry_after)
        await ws.close(code=CLOSE_POLICY)
        return

    limits = ConnLimits()
    close_code = CLOSE_NORMAL
    connections_by_ip.setdefault(ip, set()).add(ws)

    try:
        await matchmaker.connect(ws)
        while True:

            raw = await ws.receive_text()

            code = await handle_frame(
                ws,
                raw,
                limits,
                ip,
            )

            if code is not None:
                close_code = code
                break

    except WebSocketDisconnect:
        return

    finally:
        await matchmaker.disconnect(ws)
        ip_connections = connections_by_ip.get(ip)
        if ip_connections is not None:
            ip_connections.discard(ws)
            if not ip_connections:
                connections_by_ip.pop(ip, None)

    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await ws.close(code=close_code)


# --------------------------------------------------
# Static Files
# --------------------------------------------------
# Keep this LAST because mounting at "/" catches all
# remaining HTTP paths.
#
# /style.css  -> static/style.css
# /js/app.js  -> static/js/app.js
#
# The explicit "/" route above serves index.html.

app.mount(
    "/",
    StaticFiles(directory=STATIC_DIR),
    name="static",
)
