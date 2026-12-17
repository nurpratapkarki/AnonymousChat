"""Pairing logic for AnonChat.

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
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.waiting: deque[Any] = deque()
        self.sockets: set[Any] = set()
        self.partners: dict[Any, Any] = {}
        self._clock = clock
        self.messages_total = 0
        self._recent: deque[float] = deque()   # delivery times, last 60s only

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

    async def relay(self, ws: Any, text: str) -> bool:
        partner = self.partners.get(ws)
        if partner is None:
            await self._send(ws, NO_PARTNER)
            return False
        if not await self._send(partner, {"type": "msg", "text": text}):
            await self.disconnect(partner)  # also tells ws the partner left
            return False
        self._count_message()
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

    def stats(self) -> dict:
        """Anonymous totals only. Counts delivered messages, never their content."""
        self._prune(self._clock())
        return {
            "online": len(self.sockets),
            "chatting": len(self.partners),
            "waiting": len(self.waiting),
            "messages_total": self.messages_total,
            "messages_per_minute": len(self._recent),
        }