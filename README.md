# AnonChat

AnonChat is a lightweight, browser-based chat that pairs people with an available stranger. It uses FastAPI and WebSockets to match visitors, relay messages in real time, and report live service statistics. The frontend is plain HTML, CSS, and JavaScript; no frontend build step is required.

Chats and connection state are held in server memory. There are no accounts, database, or message history: messages are relayed to the current partner and are not saved by the application. This is not a guarantee of anonymity or confidentiality at the network, browser, hosting, or server-operator level. Avoid sharing personal or sensitive information.

## Features

- Automatically pairs each new connection with the next person waiting.
- Relays text messages and typing indicators between chat partners.
- Lets either person leave a conversation and find another partner.
- Shows live online, chatting, waiting, and message counts.
- Applies per-connection message rate limits.
- Provides a responsive interface with light and dark color schemes.

## Requirements

- Python 3.11 or newer
- `pip`

## Run locally

From the project directory, create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell, activate it with:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install the application and its development/test dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Start the development server:

```bash
uvicorn app.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Open the same address in a second browser window or device to test matching and chat. The server serves the interface from `app/static/` and automatically opens a WebSocket connection when the page loads.

To allow other devices on your local network to connect, bind Uvicorn to all interfaces:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Use the host machine's local network IP address from those devices. Binding to `0.0.0.0` exposes the development server to reachable networks; only do this on a trusted network. For public deployment, use an appropriately configured production ASGI server and HTTPS-capable reverse proxy so WebSocket connections use `wss://`.

## Run the tests

With the development dependencies installed, run:

```bash
python -m pytest
```

The test suite covers WebSocket pairing and message handling, rate limiting, and live statistics.

## How to use

- **Chat:** When another visitor is available, the server pairs you automatically. Send a message using the input field.
- **Next:** Select **Next** to leave the current partner and look for another. While connected, the button asks for confirmation before switching.
- **Exit:** Select **Exit** to leave the chat and close your connection.
- **Text commands:** `/next` switches partners and `/exit` leaves the chat.
- **Typing:** Typing indicators are sent while composing a message and disappear after a short pause.
- **Live statistics:** The ticker refreshes periodically. `online` counts connected sockets, `chatting` counts sockets currently paired, `waiting` counts people waiting for a partner, `msgs/min` counts messages successfully delivered in the last 60 seconds, and `sent so far` counts successfully delivered messages since the server started.

Messages are limited to 2,000 characters. Per connection, the server allows at most 5 messages in 5 seconds and 40 messages in 60 seconds. A message over either limit is dropped and the sender is notified; repeated rate-limit violations can close the connection.

## HTTP and WebSocket endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Serves the chat interface. |
| `GET /api/stats` | Returns live aggregate counters as JSON. |
| `WS /ws` | Accepts chat, typing, next, and exit events. |

The WebSocket endpoint accepts JSON frames with these client event types:

```json
{"type":"msg","text":"Hello"}
{"type":"typing"}
{"type":"next"}
{"type":"exit"}
```

Message frames may also include an integer `id`; if a message is rate-limited, the server includes that ID in its notification so the browser can mark the message as not sent. The server responds with message frames, typing events, and system events such as `waiting`, `connected`, `partner_left`, `no_partner`, and `rate_limited`.

`GET /api/stats` returns an object with `online`, `chatting`, `waiting`, `messages_total`, and `messages_per_minute` fields. These are aggregate in-memory counters; the endpoint does not return message text or user identities.

## Project layout

```text
app/
  main.py             FastAPI routes and WebSocket handling
  matchmaker.py       In-memory pairing, relay, and statistics
  ratelimit.py        Sliding-window rate limiter
  static/
    index.html        Chat page
    js/app.js         Browser behavior and WebSocket client
    style.css         Responsive styles
tests/
  test_matchmaker.py  Pairing and relay tests
  test_ratelimit.py   Rate limiter tests
  test_ws.py          HTTP and WebSocket integration tests
pyproject.toml        Package metadata and development dependencies
```

## Runtime and data notes

- Pairing, connections, and counters exist only in the running process and reset when it stops.
- Run a single application worker if you want all visitors to share the same in-memory waiting queue and statistics. Multiple workers have separate state and cannot match visitors across workers.
- The application has no authentication, persistence, or built-in moderation.
- The root-level `index.html` is not the page served by the application; the active page and its assets are under `app/static/`.
