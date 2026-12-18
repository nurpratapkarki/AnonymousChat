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
from .retention import RetentionMixin
from .store import ModerationStore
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
