import contextlib
import json
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.matchmaker import Matchmaker
from app.ratelimit import SlidingWindowLimiter


# --------------------------------------------------
# Configuration
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
INDEX_FILE = STATIC_DIR / "index.html"

MAX_TEXT = 2000

# A message must fit every (max messages, seconds) rule.
MESSAGE_RULES = ((5, 5.0), (40, 60.0))

# Rejected messages tolerated per minute before the socket is closed.
STRIKE_RULES = ((5, 60.0),)

CLOSE_NORMAL = 1000
CLOSE_POLICY = 1008


# --------------------------------------------------
# Application
# --------------------------------------------------

app = FastAPI()

matchmaker = Matchmaker()


# --------------------------------------------------
# HTTP Routes
# --------------------------------------------------

@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(INDEX_FILE)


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
        self.messages = SlidingWindowLimiter(MESSAGE_RULES)
        self.strikes = SlidingWindowLimiter(STRIKE_RULES)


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
) -> int | None:
    """Process one client frame. Returns a close code when needed."""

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
            wait = limits.messages.check()

            if wait:
                return await reject_message(
                    ws,
                    frame,
                    wait,
                    limits,
                )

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
    await matchmaker.connect(ws)

    limits = ConnLimits()
    close_code = CLOSE_NORMAL

    try:
        while True:

            raw = await ws.receive_text()

            code = await handle_frame(
                ws,
                raw,
                limits,
            )

            if code is not None:
                close_code = code
                break

    except WebSocketDisconnect:
        return

    finally:
        await matchmaker.disconnect(ws)

    with contextlib.suppress(Exception):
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
