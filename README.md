# OnlineWStrangers

OnlineWStrangers is a lightweight, browser-based chat that pairs people with an available stranger. It uses FastAPI and WebSockets to match visitors, relay messages in real time, and report live service statistics. The frontend is plain HTML, CSS, and JavaScript; no frontend build step is required.

<!--
  Add a screenshot or a short screen recording here. A GIF showing a reply and a
  reaction on a phone-sized window works well, for example:
  ![Chat demo](docs/demo.gif)
-->

Chats and connection state are held in server memory. Message content is relayed to the current partner and is not saved by the application. Abuse enforcement stores canonicalized client IP addresses, event timestamps, hashed duplicate-message fingerprints, bans, and audit records in a local SQLite database; IP addresses can identify or be shared by multiple people. There are no accounts or message history. This is not a guarantee of anonymity or confidentiality at the network, browser, hosting, or server-operator level. Avoid sharing personal or sensitive information.

## Features

- Automatically pairs each new connection with the next person waiting.
- Relays text messages and typing indicators between chat partners.
- Replies to a specific message, shown as a quoted bubble above the reply with a "You replied to Stranger" style label.
- Emoji reactions on any message, with one reaction per person.
- Copies any message to the clipboard, with a visible confirmation.
- Groups quick back-to-back messages from the same person into one tidy block.
- Lets either person leave a conversation and find another partner.
- Shows live online, chatting, waiting, and message counts.
- Applies persistent, shared per-IP message and connection rate limits.
- Filters configured English and Nepali terms, with conservative evasion detection.
- Records rolling violations, escalating bans, and privacy-conscious audit events.
- Provides a responsive interface for desktop, tablet, phone, and landscape phone, with light and dark color schemes and a strict two-color palette.
- Keeps the newest messages visible when a mobile keyboard opens, and shows an unread count in the browser tab while the page is in the background.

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
export BAN_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
uvicorn app.main:app --reload
```

Keep the same `BAN_SECRET` value when restarting the app; changing or losing it
prevents the server from matching existing moderation records. Store it securely
and never commit it to the repository.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Open the same address in a second browser window or device to test matching and chat. The server serves the interface from `app/static/` and automatically opens a WebSocket connection when the page loads.

To allow other devices on your local network to connect, bind Uvicorn to all interfaces:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Use the host machine's local network IP address from those devices. Binding to `0.0.0.0` exposes the development server to reachable networks; only do this on a trusted network. For public deployment, use an appropriately configured production ASGI server and HTTPS-capable reverse proxy so WebSocket connections use `wss://`.

Note that browsers only allow the modern clipboard API on HTTPS pages and on `localhost`. When the page is opened over plain HTTP, for example from another device on your network, the copy button falls back to an older method that still works in most browsers.

## Run the tests

With the development dependencies installed, run:

```bash
python -m pytest
```

The suite covers WebSocket pairing and message handling, persistent rate limiting,
filtering/evasion cases, IP handling, bans, schema upgrades, audit persistence, and
concurrent SQLite writes.

## How to use

- **Chat:** When another visitor is available, the server pairs you automatically. Send a message using the input field.
- **Next:** Select **Next** to leave the current partner and look for another. While connected, the button asks for confirmation before switching.
- **Exit:** Select **Exit** to leave the chat and close your connection.
- **Text commands:** `/next` switches partners and `/exit` leaves the chat.
- **Typing:** Typing indicators are sent while composing a message and disappear after a short pause.
- **Reply:** On a computer, hover over a message and press the reply button. On a touch screen, swipe a message to the right. A preview of the quoted message appears above the input; send your message to post the reply, or cancel the preview to drop it.
- **React:** On a computer, hover over a message and press the smiley button. On a touch screen, press and hold the message. Choose one of five emoji; choosing a different one replaces your reaction and choosing the same one removes it.
- **Copy:** Open the same menu and press the copy button. A tick confirms the text was copied. Pressing Escape closes any open menu.
- **Live statistics:** The ticker refreshes periodically. `online` counts connected sockets, `chatting` counts sockets currently paired, `waiting` counts people waiting for a partner, `msgs/min` counts messages successfully delivered in the last 60 seconds, and `sent so far` counts successfully delivered messages since the server started.

## Moderation and abuse controls

Messages are limited to 2,000 characters and are rejected rather than silently
truncated. The original message is relayed unchanged only after moderation allows
it. The filter applies Unicode NFKC normalization, case folding, whitespace and
word-boundary-aware phrase matching, and conservative punctuation, repeated-letter,
and Greek/Cyrillic homoglyph detection. It does not flag every non-ASCII character;
ordinary Nepali and other non-Latin writing remains valid.

Warning terms are delivered with a warning. Blocked terms are never delivered, and
blocked rules win if a term appears in both lists. A warning or block creates a
timestamped violation. The default rolling window is 30 days: the first violation
warns, the second creates a 10-minute ban, the third a 10-hour ban, and the fourth
and later a 14-day ban. These are policy defaults, not identity proof: people behind
one NAT or mobile carrier may share an IP.

SQLite stores independent accepted/rejected message events for a 5-message/5-second
burst limit, a 40-message/60-second limit, and duplicate-message detection (five
identical normalized messages in 60 seconds). It also limits each IP to 20 WebSocket
connections per minute. Three rate rejections in a minute create a 60-second
cooldown. Rejected attempts are not recorded as accepted deliveries. Socket-local
strikes still close a persistently abusive socket, but SQLite is the enforcement
source of truth across sockets and restarts.

`app/moderation/config.py` contains `ModerationConfig`, the centralized policy object.
Defaults may be replaced in application configuration, and these environment
variables provide common deployment overrides:

| Variable | Purpose |
| --- | --- |
| `BAN_SECRET` | Required stable secret used to hash IP and device identifiers for moderation storage. |
| `ONLINEWSTRANGERS_MODERATION_DB` | SQLite database path (default `onlinewstrangers.sqlite3`). |
| `ONLINEWSTRANGERS_WARNING_TERMS` / `ONLINEWSTRANGERS_BLOCKED_TERMS` | Comma-separated term lists that replace the defaults. |
| `ONLINEWSTRANGERS_MAX_MESSAGE_LENGTH` / `ONLINEWSTRANGERS_MAX_FILTER_INPUT` | Transport and filter input caps. |
| `ONLINEWSTRANGERS_BURST_LIMIT` / `ONLINEWSTRANGERS_MESSAGES_PER_MINUTE` | Persistent message-rate thresholds. |
| `ONLINEWSTRANGERS_DUPLICATE_LIMIT` / `ONLINEWSTRANGERS_CONNECTION_LIMIT` | Duplicate-message and session-creation thresholds. |
| `ONLINEWSTRANGERS_TRUSTED_PROXIES` | Comma-separated trusted proxy IPs or CIDRs. |

For a tailored escalation schedule, cooldown duration, retention period, or scoring
weights, construct `ModerationConfig` with the desired values when the application
starts. The `ban_escalation` tuple holds `(minimum_violations, duration_seconds)`
pairs. Permanent bans require an explicit `manual_ban(..., duration=None)` action.

### IP addresses and proxies

The direct socket peer is validated with Python's `ipaddress` module; IPv4-mapped
IPv6 addresses share their IPv4 bucket. `X-Forwarded-For` is ignored unless the
direct peer belongs to `ONLINEWSTRANGERS_TRUSTED_PROXIES`. When a proxy is trusted, the
right-most untrusted forwarded address is used. Do not set that variable merely
because a client can send forwarded headers: doing so would allow identity spoofing.

### Audit, manual actions, and retention

The moderation database is initialized and migrated automatically at startup. The
migration preserves the old `message_events` and `ip_moderation` records and keeps
an existing unexpired legacy ban enforceable. New tables record violations, active
and expired bans, connection/message rate events, explainable suspicion scores, and
audit events with UUIDs. Audit data contains reasons, durations, sources, and small
operational metadata; it does not contain complete private messages, passwords,
cookies, tokens, or session IDs. Duplicate detection stores SHA-256 fingerprints,
not message text.

Administrative tooling can call the store directly after validating an operator's
authorization (the anonymous public WebSocket has no moderation commands):

```python
from app.moderation import ModerationStore

store = ModerationStore("onlinewstrangers.sqlite3")
store.manual_ban("203.0.113.8", "operator review", duration=3600)
store.manual_ban("203.0.113.8", "severe abuse")  # explicit permanent ban
store.manual_unban("203.0.113.8", "appeal accepted")
store.cleanup_expired_data()
```

The default retention period is 30 days. `cleanup_expired_data()` removes old event
and audit rows and old revoked/expired bans, but never an active ban. Restrict access
to the SQLite file, choose a retention period appropriate to your jurisdiction, and
document the processing of IP addresses for your users.

SQLite runs in WAL mode with foreign keys and a five-second busy timeout. This is a
good fit for one ASGI worker and modest write volume. It remains a single-writer
database, so high-volume or multi-host deployments need an intentionally designed
shared moderation store; this application does not add Redis or another service.

## HTTP and WebSocket endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Serves the chat interface. |
| `GET /api/stats` | Returns live aggregate counters as JSON. |
| `WS /ws` | Accepts chat, typing, reaction, next, and exit events. |

The WebSocket endpoint accepts JSON frames with these client event types:

```json
{"type":"msg","text":"Hello","id":1,"message_id":"k3x9-1"}
{"type":"msg","text":"Same here","id":2,"message_id":"k3x9-2","reply_to":"p7q2-5"}
{"type":"reaction","message_id":"p7q2-5","emoji":"👍","active":true}
{"type":"typing"}
{"type":"next"}
{"type":"exit"}
```

Message frames carry an integer `id` that is local to the sender, and a string `message_id` that identifies the message to both people in the chat. A reply adds `reply_to`, the `message_id` of the message being answered; the browser looks the quoted text up from messages it already displays, so the quote is never sent over the wire. A reaction frame names the target `message_id`, one of the supported emoji (❤️ 😂 👍 😮 😢), and whether it is being added (`active: true`) or removed (`active: false`). If a message is rejected, the server includes the integer `id` in its notification so the browser can mark the message as not sent.

The server responds with message frames, reaction frames, typing events, and system events such as `waiting`, `connected`, `partner_left`, `no_partner`, `rate_limited`, `moderation_warning`, and `restricted`.

`GET /api/stats` returns an object with `online`, `chatting`, `waiting`, `messages_total`, and `messages_per_minute` fields. These are aggregate in-memory counters; the endpoint does not return message text or user identities.

## Project layout

```text
app/
  main.py                   FastAPI routes and WebSocket handling
  matchmaker.py             In-memory pairing, relay, and statistics
  moderation/
    __init__.py             Stable public imports for the moderation package
    audit.py                Audit metadata and event persistence
    bans.py                 Ban lifecycle and manual ban operations
    config.py               Policy configuration and compatibility constants
    engine.py               Moderation policy orchestration
    filtering.py            Text filtering, normalization, and fingerprints
    ip.py                   IP canonicalization and trusted-proxy resolution
    models.py               Moderation result data models
    rate_limits.py          Persistent message and connection rate limits
    retention.py            Expired-data cleanup and retention
    schema.py               SQLite schema and migration initialization
    store.py                SQLite connections and storage transactions
    violations.py           Violation recording, scoring, and escalation
  ratelimit.py               Socket-local strike limiter
  limiter.py                 Empty placeholder
  static/
    index.html               Chat page
    landing.html             Landing page
    css/
      base.css               Shared palette, reset, and components
      landing.css            Landing page styles
      chat.css               Chat shell, composer, and exit screen
      messages.css           Message bubbles, replies, and reactions
      responsive.css         Responsive and reduced-motion rules
    js/
      app.js                 Compatibility entry point
      main.js                Startup and event wiring
      dom.js                 DOM element lookups
      state.js               Shared mutable state
      viewport.js            Mobile viewport and keyboard handling
      stats.js               Live statistics ticker
      log.js                 Chat log, notices, and typing indicator
      messages.js            Message creation, replies, and grouping
      reactions.js           Reaction state and picker
      gestures.js             Long-press and swipe gestures
      socket.js               WebSocket connection and frame handling
tests/
  test_matchmaker.py         Pairing and relay tests
  test_ratelimit.py          Rate limiter tests
  test_ws.py                 HTTP and WebSocket integration tests
  test_moderation.py         Moderation policy tests
  test_moderation_strict.py  Moderation, migration, and concurrency tests
.github/workflows/ci.yml     Ruff and pytest checks
pyproject.toml               Package metadata and development dependencies
```

## Design decisions

- **Text only, no file sharing.** Files are where most abuse, malware, and legal exposure on anonymous chat sites come from, so the app deliberately relays text and nothing else.
- **No message storage.** Messages pass through server memory to the partner and are not written anywhere. Duplicate-message detection stores only SHA-256 fingerprints, and audit records hold reasons and durations rather than conversations.
- **Bans expire and escalate.** IP addresses are shared by people on the same network or mobile carrier, so punishments start as a warning and grow from minutes to hours to days. Permanent bans are only possible through an explicit operator action.
- **SQLite is the source of truth for enforcement.** Limits and bans survive restarts and apply across sockets, while socket-local strikes quickly cut off a connection that keeps misbehaving.
- **Moderation is split by responsibility.** Filtering, storage, and policy live in separate modules; the public import path `app.moderation` stayed stable.
- **Proxy headers are not trusted by default.** `X-Forwarded-For` is only read when the direct peer is a configured trusted proxy, which prevents visitors from faking their address to dodge bans.
- **One worker, in memory.** Pairing state lives in a single process, which keeps the code simple and the matching instant. Scaling beyond one process would need a shared store, which is outside the scope of this project.
- **Native ES modules, no build step.** The browser frontend uses native ES modules to organize its code without bundling. It uses DOM methods and `textContent` rather than `innerHTML`, so message text is never interpreted as markup.
- **Replies are built outside the bubble.** The quoted message and its "replied to" label sit above the real message and tuck behind it, in the style of common messaging apps. On touch screens the whole message slides together when swiped.

## Deploying publicly

- Serve the app over HTTPS behind a reverse proxy so the browser uses `wss://`. Make sure the proxy forwards WebSocket upgrades and does not close idle connections too quickly.
- Set `ONLINEWSTRANGERS_TRUSTED_PROXIES` to your proxy's address so bans apply to real visitors and not to the proxy itself.
- Run a single worker, and keep the SQLite file in a location only the application can read and write.
- Set a persistent, high-entropy `BAN_SECRET` in the deployment environment; do not rotate or lose it while retaining the moderation database.
- Keep secrets and private term lists in environment variables, not in the repository.
- Publish a short terms page and privacy notice that say what is logged and for how long, add an adults-only notice, and consider a report button. Rules differ between countries, so get proper legal advice before running a public service at scale.

## Runtime and data notes

- Pairing, connections, and counters exist only in the running process and reset when it stops.
- Run a single application worker if you want all visitors to share the same in-memory waiting queue and statistics. Multiple workers have separate state and cannot match visitors across workers.
- The application has no authentication; pairing state and message text are not persisted.
- The root-level `index.html` is not the page served by the application; the active page and its assets are under `app/static/`.

## Credits

The reply arrow icon is from [Material Icons](https://fonts.google.com/icons) by Google, used under the Apache License 2.0.