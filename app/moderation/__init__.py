"""Persistent, privacy-conscious moderation for OnlineWStrangers.

The module deliberately keeps SQLite access synchronous and short-lived. FastAPI
handlers call it for small indexed transactions only; operational database
connections close when their transaction completes.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import sqlite3
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .constants import (
    BAN_DURATIONS,
    ENGLISH_BLOCKED_TERMS,
    ENGLISH_WARNING_TERMS,
    MESSAGE_RULES,
    NEPALI_BLOCKED_TERMS,
    NEPALI_WARNING_TERMS,
)
from .config import ModerationConfig
from .errors import ModerationStorageError
from .ip import _trusted_networks, canonicalize_ip, resolve_client_ip
from .schema import initialize_schema
from .audit import AuditMixin
from .bans import BanMixin
from .rate_limits import RateLimitMixin
from .violations import ViolationMixin
from .models import FilterResult, ModerationDecision, RateLimitResult, ViolationResult
from .filtering import (
    MessageFilter,
    _HOMOGLYPHS,
    _REPEATED_ASCII,
    _fingerprint,
    _is_word_character,
    _normalise_for_filter,
    _rule_pattern,
    contains_blocked_term,
    contains_warning_term,
)


















class ModerationStore(AuditMixin, BanMixin, RateLimitMixin, ViolationMixin):
    """SQLite repository for rate events, violations, bans and audits."""

    def __init__(
        self,
        path: str | Path,
        clock: Callable[[], float] = time.time,
        config: ModerationConfig | None = None,
    ) -> None:
        self.path = str(path)
        self.clock = clock
        self.config = config or ModerationConfig()
        self._last_cleanup = float("-inf")
        self._memory_db: sqlite3.Connection | None = None
        if self.path == ":memory:":
            # Each normal :memory: connection is distinct; keep one only for
            # this test-oriented special case.
            self._memory_db = self._new_connection()
        else:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _new_connection(self) -> sqlite3.Connection:
        try:
            db = sqlite3.connect(
                self.path,
                timeout=self.config.busy_timeout_ms / 1000,
                isolation_level=None,
                check_same_thread=(self.path != ":memory:"),
            )
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute(f"PRAGMA busy_timeout = {int(self.config.busy_timeout_ms)}")
            return db
        except sqlite3.Error as exc:
            raise ModerationStorageError("moderation storage unavailable") from exc

    @staticmethod
    def _canonical_ip(ip: str) -> str:
        """Keep direct administrative calls in the same canonical IP bucket."""

        return canonicalize_ip(ip)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = self._memory_db or self._new_connection()
        try:
            yield db
        except sqlite3.Error as exc:
            if db.in_transaction:
                db.rollback()
            raise ModerationStorageError("moderation storage operation failed") from exc
        finally:
            if db is not self._memory_db:
                db.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.commit()
            except sqlite3.Error as exc:
                if db.in_transaction:
                    db.rollback()
                raise ModerationStorageError("moderation storage operation failed") from exc

    def _initialize(self) -> None:
        with self._connection() as db:
            try:
                db.execute("PRAGMA journal_mode = WAL")
            except sqlite3.Error as exc:
                raise ModerationStorageError("moderation schema initialization failed") from exc

        with self._write() as db:
            initialize_schema(db, self.clock())





















    def cleanup_expired_data(self) -> dict[str, int]:
        """Apply retention; active bans are never deleted."""

        now = self.clock()
        with self._write() as db:
            deleted = self._cleanup(db, now)
            self._last_cleanup = now
            return deleted

    def _maybe_cleanup(self, db: sqlite3.Connection, now: float) -> None:
        if now - self._last_cleanup >= self.config.cleanup_interval:
            self._cleanup(db, now)
            self._last_cleanup = now

    def _cleanup(self, db: sqlite3.Connection, now: float) -> dict[str, int]:
        cutoff = now - self.config.retention_seconds
        deleted: dict[str, int] = {}
        deleted["message_events"] = db.execute(
            "DELETE FROM message_events WHERE occurred_at < ?", (cutoff,)
        ).rowcount
        deleted["connection_events"] = db.execute(
            "DELETE FROM connection_events WHERE occurred_at < ?", (cutoff,)
        ).rowcount
        deleted["moderation_violations"] = db.execute(
            "DELETE FROM moderation_violations WHERE occurred_at < ?", (cutoff,)
        ).rowcount
        deleted["moderation_audit_events"] = db.execute(
            "DELETE FROM moderation_audit_events WHERE occurred_at < ?", (cutoff,)
        ).rowcount
        deleted["suspicion_scores"] = db.execute(
            "DELETE FROM suspicion_scores WHERE updated_at < ?", (cutoff,)
        ).rowcount
        # Expired/revoked historical bans can be pruned; active ones cannot.
        deleted["moderation_bans"] = db.execute(
            """DELETE FROM moderation_bans
            WHERE (revoked_at IS NOT NULL AND revoked_at < ?)
               OR (ends_at IS NOT NULL AND ends_at < ? AND expired_logged_at IS NOT NULL)""",
            (cutoff, cutoff),
        ).rowcount
        return deleted


class ModerationEngine:
    """Policy orchestration used by the HTTP/WebSocket lifecycle."""

    def __init__(self, store: ModerationStore, config: ModerationConfig | None = None) -> None:
        self.store = store
        self.config = config or store.config
        self.filter = MessageFilter(self.config.warning_terms, self.config.blocked_terms)

    def check_ban(self, ip: str) -> ModerationDecision | None:
        until = self.store.active_ban_until(ip)
        if until is None:
            return None
        if until == float("inf"):
            return ModerationDecision(False, banned=True, reason="banned")
        return ModerationDecision(
            False,
            banned=True,
            reason="banned",
            retry_after=max(1.0, until - self.store.clock()),
        )

    def check_connection(self, ip: str) -> ModerationDecision:
        ban = self.check_ban(ip)
        if ban is not None:
            return ban
        rate = self.store.check_connection(ip)
        return ModerationDecision(
            rate.allowed,
            rate_limited=not rate.allowed,
            reason=rate.reason,
            retry_after=rate.retry_after,
        )

    def evaluate_message(self, ip: str, text: str) -> ModerationDecision:
        """Evaluate content first, then persistent anti-spam controls.

        Warning terms remain deliverable until a ban triggers. Blocked terms are
        never deliverable. Audits and rate data contain no full message content.
        """

        ban = self.check_ban(ip)
        if ban is not None:
            return ban
        if not isinstance(text, str) or not text:
            return ModerationDecision(False, blocked=True, reason="invalid_message")
        if len(text) > self.config.max_message_length:
            return ModerationDecision(False, blocked=True, reason="message_too_long")
        if len(text) > self.config.max_filter_input:
            return ModerationDecision(False, blocked=True, reason="filter_input_too_long")
        filtered = self.filter.evaluate(text)
        review = False
        if filtered.blocked or filtered.warning or filtered.suspicious:
            review = self.store.record_suspicion(ip, filtered)
        if filtered.blocked:
            violation = self.store.record_violation_detail(ip, "blocked_term", _fingerprint(text))
            retry = (
                0.0
                if violation.banned_until is None
                else max(1.0, violation.banned_until - self.store.clock())
            )
            return ModerationDecision(
                False,
                warning=violation.banned_until is None,
                blocked=True,
                banned=violation.banned_until is not None,
                reason="blocked_term",
                retry_after=retry,
                violation_count=violation.count,
                review_required=review or violation.review_required,
            )
        if filtered.warning:
            rate = self.store.check_message(ip, text)
            if not rate.allowed:
                return ModerationDecision(
                    False,
                    rate_limited=True,
                    reason=rate.reason,
                    retry_after=rate.retry_after,
                    review_required=review,
                )
            violation = self.store.record_violation_detail(ip, "warning_term")
            # Preserve established UX: this frame delivers, then a resulting
            # escalation closes the session if required.
            return ModerationDecision(
                True,
                warning=True,
                banned=violation.banned_until is not None,
                reason="warning_term",
                retry_after=0.0
                if violation.banned_until is None
                else max(1.0, violation.banned_until - self.store.clock()),
                violation_count=violation.count,
                review_required=review or violation.review_required,
            )
        rate = self.store.check_message(ip, text)
        return ModerationDecision(
            rate.allowed,
            rate_limited=not rate.allowed,
            reason=rate.reason,
            retry_after=rate.retry_after,
            review_required=review,
        )
