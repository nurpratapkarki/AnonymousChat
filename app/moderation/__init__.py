"""Persistent, privacy-conscious moderation for OnlineWStrangers.

The module deliberately keeps SQLite access synchronous and short-lived. FastAPI
handlers call it for small indexed transactions only; operational database
connections close when their transaction completes.
"""

from __future__ import annotations

from .config import ModerationConfig
from .constants import (
    BAN_DURATIONS,
    ENGLISH_BLOCKED_TERMS,
    ENGLISH_WARNING_TERMS,
    MESSAGE_RULES,
    NEPALI_BLOCKED_TERMS,
    NEPALI_WARNING_TERMS,
)
from .engine import ModerationEngine
from .errors import ModerationStorageError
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
from .ip import _trusted_networks, canonicalize_ip, resolve_client_ip
from .models import FilterResult, ModerationDecision, RateLimitResult, ViolationResult
from .store import ModerationStore

__all__ = [
    "BAN_DURATIONS",
    "ENGLISH_BLOCKED_TERMS",
    "ENGLISH_WARNING_TERMS",
    "FilterResult",
    "MESSAGE_RULES",
    "MessageFilter",
    "ModerationConfig",
    "ModerationDecision",
    "ModerationEngine",
    "ModerationStorageError",
    "ModerationStore",
    "NEPALI_BLOCKED_TERMS",
    "NEPALI_WARNING_TERMS",
    "RateLimitResult",
    "ViolationResult",
    "canonicalize_ip",
    "contains_blocked_term",
    "contains_warning_term",
    "resolve_client_ip",
]
