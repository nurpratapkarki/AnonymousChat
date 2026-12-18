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
from .engine import ModerationEngine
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











































