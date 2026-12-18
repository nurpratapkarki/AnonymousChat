import contextlib
import json
import logging
import math
import os
from collections.abc import AsyncGenerator
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.matchmaker import Matchmaker
from app.moderation import (
    ModerationConfig,
    ModerationDecision,
    ModerationEngine,
    ModerationStorageError,
    ModerationStore,
    resolve_client_ip,
)
from app.moderation.ip import validate_ban_secret
from app.ratelimit import SlidingWindowLimiter

# --------------------------------------------------
# Configuration
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
INDEX_FILE = STATIC_DIR / "landing.html"
CHAT_FILE = STATIC_DIR / "index.html"

# Rejected messages tolerated per minute before the socket is closed.
STRIKE_RULES = ((5, 60.0),)

CLOSE_NORMAL = 1000
CLOSE_POLICY = 1008
CLOSE_TRY_AGAIN_LATER = 1013

logger = logging.getLogger(__name__)


# --------------------------------------------------
# Application
# --------------------------------------------------


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    validate_ban_secret()
    yield


app = FastAPI(lifespan=lifespan)

matchmaker = Matchmaker()
moderation_config = ModerationConfig.from_environment(os.environ)
moderation_store = ModerationStore(
    os.environ.get("ONLINEWSTRANGERS_MODERATION_DB", "onlinewstrangers.sqlite3"),
    config=moderation_config,
)
connections_by_ip: dict[str, set[WebSocket]] = {}


def _moderation_engine() -> ModerationEngine:
    """Build a lightweight engine around the current store.

    Keeping this lookup dynamic retains test and deployment configurability when
    the store is intentionally replaced during startup.
    """

    return ModerationEngine(moderation_store)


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
    if retry_after <= 0:
        return "This connection is restricted from chatting."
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
    await ws.send_json(
        {
            "type": "system",
            "event": "restricted",
            "text": _restriction_text(retry_after),
            "retry_after": retry_after,
            "id": msg_id if isinstance(msg_id, int) else None,
            "delivered": delivered,
        }
    )


async def _send_temporary_failure(ws: WebSocket, frame: dict | None = None) -> None:
    """Fail closed without exposing database implementation details."""

    msg_id = frame.get("id") if frame else None
    await ws.send_json(
        {
            "type": "system",
            "event": "temporary_unavailable",
            "text": "Chat is temporarily unavailable. Please try again later.",
            "id": msg_id if isinstance(msg_id, int) else None,
        }
    )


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
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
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

    if limits.strikes.check() > 0:
        return CLOSE_POLICY

    msg_id = frame.get("id")

    await ws.send_json(
        {
            "type": "system",
            "event": "rate_limited",
            "text": "Slow down. That message was not delivered.",
            "retry_after": round(wait, 1),
            "id": msg_id if isinstance(msg_id, int) else None,
        }
    )

    return None


# --------------------------------------------------
# WebSocket Message Handling
# --------------------------------------------------


async def handle_frame(
    ws: WebSocket,
    raw: str,
    limits: ConnLimits,
    ip: str,
    device_id: str | None = None,
) -> int | None:
    """Process one client frame. Returns a close code when needed."""

    try:
        existing_ban = _moderation_engine().check_ban(ip, device_id)
    except ModerationStorageError:
        logger.exception("Moderation storage failed while checking an active ban")
        await _send_temporary_failure(ws)
        return CLOSE_TRY_AGAIN_LATER
    if existing_ban is not None:
        await _send_restriction(ws, math.ceil(existing_ban.retry_after))
        return CLOSE_POLICY

    try:
        frame = json.loads(raw)
        if not isinstance(frame, dict):
            raise TypeError("frame must be an object")
        kind = frame["type"]

    except (ValueError, KeyError, TypeError):
        await ws.send_json(
            {
                "type": "system",
                "event": "error",
                "text": "Bad frame.",
            }
        )
        return None

    if kind == "msg":
        text = frame.get("text", "")
        if not isinstance(text, str):
            await ws.send_json(
                {
                    "type": "system",
                    "event": "error",
                    "text": "Bad message.",
                    "id": frame.get("id") if isinstance(frame.get("id"), int) else None,
                }
            )
            return None
        message_id = frame.get("message_id")
        reply_to = frame.get("reply_to")
        if (
            message_id is not None
            and (not isinstance(message_id, str) or not 1 <= len(message_id) <= 100)
        ) or (
            reply_to is not None
            and (not isinstance(reply_to, str) or not matchmaker.has_message(ws, reply_to))
        ):
            await ws.send_json(
                {
                    "type": "system",
                    "event": "error",
                    "text": "That message could not be sent.",
                    "id": frame.get("id") if isinstance(frame.get("id"), int) else None,
                }
            )
            return None
        command = text.strip()

        if command == "/exit":
            return CLOSE_NORMAL

        if command == "/next":
            await matchmaker.next_partner(ws)

        elif command:
            try:
                decision = _moderation_engine().evaluate_message(ip, text, device_id)
            except ModerationStorageError:
                logger.exception("Moderation storage failed while evaluating a message")
                await _send_temporary_failure(ws, frame)
                return CLOSE_TRY_AGAIN_LATER

            if decision.rate_limited:
                return await reject_message(ws, frame, decision.retry_after, limits)

            if decision.blocked and decision.reason == "blocked_term" and not decision.banned:
                await _send_moderation_warning(ws, frame, decision, delivered=False)
                return None

            delivered = False
            if decision.allowed:
                # The original, unnormalized message is the only text relayed.
                delivered = await matchmaker.relay(
                    ws,
                    text,
                    message_id=message_id,
                    reply_to=reply_to,
                )

            if decision.banned:
                retry_after = math.ceil(decision.retry_after)
                await _send_restriction(ws, retry_after, frame, delivered=delivered)
                await matchmaker.disconnect(ws)
                await _restrict_other_connections(ip, ws, retry_after)
                return CLOSE_POLICY

            if decision.warning:
                await _send_moderation_warning(ws, frame, decision, delivered=delivered)

            if decision.blocked:
                # Covers validation failures without exposing implementation
                # details or accidentally delivering the rejected text.
                await ws.send_json(
                    {
                        "type": "system",
                        "event": "error",
                        "text": "That message could not be sent.",
                        "id": frame.get("id") if isinstance(frame.get("id"), int) else None,
                    }
                )

    elif kind == "typing":
        await matchmaker.typing(ws)

    elif kind == "reaction":
        message_id = frame.get("message_id")
        emoji = frame.get("emoji")
        active = frame.get("active")
        if (
            not isinstance(message_id, str)
            or not isinstance(emoji, str)
            or not isinstance(active, bool)
            or not await matchmaker.react(ws, message_id, emoji, active)
        ):
            await ws.send_json(
                {
                    "type": "system",
                    "event": "error",
                    "text": "That reaction could not be sent.",
                }
            )

    elif kind == "next":
        await matchmaker.next_partner(ws)

    elif kind == "exit":
        return CLOSE_NORMAL

    return None


async def _send_moderation_warning(
    ws: WebSocket,
    frame: dict,
    decision: ModerationDecision,
    *,
    delivered: bool,
) -> None:
    """Use the established public WebSocket response without leaking rule data."""

    msg_id = frame.get("id")
    await ws.send_json(
        {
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
            "violations": decision.violation_count,
            "delivered": delivered,
        }
    )


# --------------------------------------------------
# WebSocket Endpoint
# --------------------------------------------------


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:

    await ws.accept()
    client = ws.client
    if client is None:
        await ws.send_json(
            {
                "type": "system",
                "event": "error",
                "text": "Could not identify your connection address.",
            }
        )
        await ws.close(code=1011)
        return

    try:
        ip = resolve_client_ip(
            client.host,
            ws.headers,
            moderation_config.trusted_proxy_networks,
        )
    except ValueError:
        # Invalid direct or trusted-forwarded addresses are not assigned an
        # arbitrary identity bucket.
        await ws.send_json(
            {
                "type": "system",
                "event": "error",
                "text": "Could not identify your connection address.",
            }
        )
        await ws.close(code=CLOSE_POLICY)
        return

    # The browser sends its random device id as ?device=... when connecting.
    device_id = ws.query_params.get("device")

    try:
        connection_decision = _moderation_engine().check_connection(ip, device_id)
    except ModerationStorageError:
        logger.exception("Moderation storage failed while accepting a connection")
        await _send_temporary_failure(ws)
        await ws.close(code=CLOSE_TRY_AGAIN_LATER)
        return
    if not connection_decision.allowed:
        await _send_restriction(ws, math.ceil(connection_decision.retry_after))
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
                device_id,
            )

            if code is not None:
                close_code = code
                break

    except WebSocketDisconnect:
        return

    finally:
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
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
# /css/base.css -> static/css/base.css
# /js/main.js   -> static/js/main.js
#
# The explicit "/" route above serves index.html.

app.mount(
    "/",
    StaticFiles(directory=STATIC_DIR),
    name="static",
)
