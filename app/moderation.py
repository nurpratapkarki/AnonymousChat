"""Local message filtering, per-IP rate limits, and moderation bans."""
from __future__ import annotations

import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterator


# Add terms or phrases to customize the local filter. Warning-only terms are
# delivered; blocked terms are dropped. Blocked terms take precedence.
ENGLISH_WARNING_TERMS = (
    "crap",
    "damn",
    "fuck",
    "fucking",
    "shit",
)
ENGLISH_BLOCKED_TERMS = (
    "asshole",
    "bastard",
    "bitch",
    "bullshit",
    "fuck you",
    "go die",
    "kill yourself",
    "motherfucker",
)
NEPALI_WARNING_TERMS: tuple[str, ...] = ()
NEPALI_BLOCKED_TERMS: tuple[str, ...] = ()

MESSAGE_RULES = ((5, 5.0), (40, 60.0))
BAN_DURATIONS = {
    2: 10 * 60,
    3: 10 * 60 * 60,
    4: 14 * 24 * 60 * 60,
}


@lru_cache(maxsize=32)
def _term_patterns(terms: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    patterns = []
    for term in terms:
        normalized = unicodedata.normalize("NFKC", term).casefold().strip()
        if normalized:
            phrase = " ".join(normalized.split())
            patterns.append(re.compile(re.escape(phrase)))
    return tuple(patterns)


def _is_word_character(char: str) -> bool:
    return char == "_" or unicodedata.category(char)[0] in {"L", "M", "N"}


def contains_blocked_term(
    text: str,
    terms: tuple[str, ...] = ENGLISH_BLOCKED_TERMS + NEPALI_BLOCKED_TERMS,
) -> bool:
    return _contains_term(text, terms)


def contains_warning_term(
    text: str,
    terms: tuple[str, ...] = ENGLISH_WARNING_TERMS + NEPALI_WARNING_TERMS,
) -> bool:
    return _contains_term(text, terms)


def _contains_term(text: str, terms: tuple[str, ...]) -> bool:
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    for pattern in _term_patterns(terms):
        for match in pattern.finditer(normalized):
            start, end = match.span()
            starts_word = start == 0 or not _is_word_character(normalized[start - 1])
            ends_word = end == len(normalized) or not _is_word_character(normalized[end])
            if starts_word and ends_word:
                return True
    return False


class ModerationStore:
    """Persist per-IP message windows and escalating moderation bans."""

    def __init__(
        self,
        path: str | Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = str(path)
        self.clock = clock
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS message_events (
                    ip TEXT NOT NULL,
                    occurred_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS message_events_ip_time
                    ON message_events (ip, occurred_at);
                CREATE INDEX IF NOT EXISTS message_events_time
                    ON message_events (occurred_at);
                CREATE TABLE IF NOT EXISTS ip_moderation (
                    ip TEXT PRIMARY KEY,
                    violations INTEGER NOT NULL,
                    banned_until REAL NOT NULL
                );
                """
            )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def check_message_rate_limit(self, ip: str) -> float:
        """Record an allowed message and return any per-IP wait time."""
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = self.clock()
            db.execute(
                "DELETE FROM message_events WHERE occurred_at <= ?",
                (now - 60.0,),
            )
            hits = [
                row[0]
                for row in db.execute(
                    """
                    SELECT occurred_at FROM message_events
                    WHERE ip = ? AND occurred_at > ?
                    ORDER BY occurred_at
                    """,
                    (ip, now - 60.0),
                )
            ]

            wait = 0.0
            for limit, window in MESSAGE_RULES:
                recent = [hit for hit in hits if now - hit < window]
                if len(recent) >= limit:
                    wait = max(wait, window - (now - recent[-limit]))

            if wait <= 0:
                db.execute(
                    "INSERT INTO message_events (ip, occurred_at) VALUES (?, ?)",
                    (ip, now),
                )
                return 0.0
            return wait

    def active_ban_until(self, ip: str) -> float | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT banned_until FROM ip_moderation WHERE ip = ?",
                (ip,),
            ).fetchone()
        if row is not None and row[0] > self.clock():
            return float(row[0])
        return None

    def record_violation(self, ip: str) -> tuple[int, float | None]:
        """Increment an IP's lifetime violation count and apply its next ban."""
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT violations FROM ip_moderation WHERE ip = ?",
                (ip,),
            ).fetchone()
            violations = (row[0] if row else 0) + 1
            duration = BAN_DURATIONS.get(violations, BAN_DURATIONS[4]) if violations >= 2 else 0
            banned_until = self.clock() + duration if duration else 0.0
            db.execute(
                """
                INSERT INTO ip_moderation (ip, violations, banned_until)
                VALUES (?, ?, ?)
                ON CONFLICT(ip) DO UPDATE SET
                    violations = excluded.violations,
                    banned_until = excluded.banned_until
                """,
                (ip, violations, banned_until),
            )
            return violations, banned_until or None
