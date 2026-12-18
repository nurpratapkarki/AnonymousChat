"""Pairing logic for OnlineWStrangers.

No web framework imports. A socket is anything with an async
`send_json(frame)` method, which Starlette's WebSocket already has.
All state is in memory and disappears when the process stops.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any, Callable


def _system(event: str, text: str) -> dict:
    return {"type": "system", "event": event, "text": text}


WAITING = _system("waiting", "Looking for a stranger...")
CONNECTED = _system("connected", "You are now chatting with a stranger.")
PARTNER_LEFT = _system("partner_left", "The stranger has left the chat.")
NO_PARTNER = _system("no_partner", "Nobody is here yet. Hang tight.")


class Matchmaker:
    REACTIONS = {"❤️", "😂", "👍", "😮", "😢", "😡", "👎", "🎉", "💯", "🔥"}

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.waiting: deque[Any] = deque()
        self.sockets: set[Any] = set()
        self.partners: dict[Any, Any] = {}
        self._message_ids: dict[Any, set[str]] = {}
        self._clock = clock
        self.messages_total = 0
        self._recent: deque[float] = deque()  # delivery times, last 60s only

    # ---- small helpers -------------------------------------------------

    def partner_of(self, ws: Any) -> Any | None:
        return self.partners.get(ws)

    def is_waiting(self, ws: Any) -> bool:
        return ws in self.waiting

    @staticmethod
    async def _send(ws: Any, frame: dict) -> bool:
        """Send one frame. Returns False if the socket is dead."""
        try:
            await ws.send_json(frame)
            return True
        except Exception:
            return False

    def _unpair(self, ws: Any) -> Any | None:
        """Break the pairing synchronously and return the old partner."""
        partner = self.partners.pop(ws, None)
        if partner is not None:
            self.partners.pop(partner, None)
            self._message_ids.pop(ws, None)
            self._message_ids.pop(partner, None)
        return partner

    def _drop_from_queue(self, ws: Any) -> None:
        try:
            self.waiting.remove(ws)
        except ValueError:
            pass

    def _pop_waiting(self, exclude: Any) -> Any | None:
        while self.waiting:
            candidate = self.waiting.popleft()
            if candidate in self.sockets and candidate is not exclude:
                return candidate
        return None

    async def _enqueue(self, ws: Any) -> None:
        # State is changed before any await so concurrent tasks never
        # see a half-made pairing.
        partner = self._pop_waiting(exclude=ws)
        if partner is None:
            self.waiting.append(ws)
            await self._send(ws, WAITING)
            return
        self.partners[ws] = partner
        self.partners[partner] = ws
        self._message_ids[ws] = set()
        self._message_ids[partner] = set()
        await self._send(ws, CONNECTED)
        await self._send(partner, CONNECTED)

    # ---- public API ----------------------------------------------------

    async def connect(self, ws: Any) -> None:
        self.sockets.add(ws)
        await self._enqueue(ws)

    async def next_partner(self, ws: Any) -> None:
        if ws not in self.sockets:
            return
        self._drop_from_queue(ws)
        partner = self._unpair(ws)
        if partner is not None:
            await self._send(partner, PARTNER_LEFT)
        await self._enqueue(ws)

    async def disconnect(self, ws: Any) -> None:
        """Safe to call more than once for the same socket."""
        if ws not in self.sockets:
            return
        self.sockets.discard(ws)
        self._drop_from_queue(ws)
        partner = self._unpair(ws)
        if partner is not None:
            await self._send(partner, PARTNER_LEFT)

    def has_message(self, ws: Any, message_id: str) -> bool:
        return message_id in self._message_ids.get(ws, set())

    async def relay(
        self,
        ws: Any,
        text: str,
        message_id: str | None = None,
        reply_to: str | None = None,
    ) -> bool:
        partner = self.partners.get(ws)
        if partner is None:
            await self._send(ws, NO_PARTNER)
            return False

        frame = {"type": "msg", "text": text}
        if message_id is not None:
            frame["message_id"] = message_id
        if reply_to is not None:
            frame["reply_to"] = reply_to

        if not await self._send(partner, frame):
            await self.disconnect(partner)  # also tells ws the partner left
            return False
        if message_id is not None:
            self._message_ids.setdefault(ws, set()).add(message_id)
            self._message_ids.setdefault(partner, set()).add(message_id)
        self._count_message()
        return True

    async def react(
        self,
        ws: Any,
        message_id: str,
        emoji: str,
        active: bool,
    ) -> bool:
        partner = self.partners.get(ws)
        if (
            partner is None
            or emoji not in self.REACTIONS
            or message_id not in self._message_ids.get(ws, set())
        ):
            return False

        frame = {
            "type": "reaction",
            "message_id": message_id,
            "emoji": emoji,
            "active": active,
        }
        if not await self._send(ws, {**frame, "actor": "mine"}):
            await self.disconnect(ws)
            return False
        if not await self._send(partner, {**frame, "actor": "theirs"}):
            await self.disconnect(partner)
            return False
        return True

    async def typing(self, ws: Any) -> None:
        """Forward a typing event to the partner only. Dropped if no partner."""
        partner = self.partners.get(ws)
        if partner is None:
            return
        if not await self._send(partner, {"type": "typing"}):
            await self.disconnect(partner)

    # ---- live numbers --------------------------------------------------

    def _prune(self, now: float) -> None:
        while self._recent and now - self._recent[0] >= 60.0:
            self._recent.popleft()

    def _count_message(self) -> None:
        now = self._clock()
        self._prune(now)
        self._recent.append(now)
        self.messages_total += 1

    def stats(self) -> dict[str, int]:
        """Anonymous totals only. Counts delivered messages, never their content."""
        self._prune(self._clock())
        return {
            "online": len(self.sockets),
            "chatting": len(self.partners),
            "waiting": len(self.waiting),
            "messages_total": self.messages_total,
            "messages_per_minute": len(self._recent),
        }
