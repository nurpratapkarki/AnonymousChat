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

# Kept importable for existing deployments. Prefer ModerationConfig for new code.
ENGLISH_WARNING_TERMS = ("crap", "damn", "fuck", "fucking", "shit")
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

# Compatibility constants; policy is configured through ModerationConfig.
MESSAGE_RULES = ((5, 5.0), (40, 60.0))
BAN_DURATIONS = {2: 10 * 60, 3: 10 * 60 * 60, 4: 14 * 24 * 60 * 60}


class ModerationStorageError(RuntimeError):
    """The moderation database could not safely complete an operation."""


@dataclass(frozen=True)
class ModerationConfig:
    """All policy knobs in one place; durations are in seconds."""

    warning_terms: tuple[str, ...] = ENGLISH_WARNING_TERMS + NEPALI_WARNING_TERMS
    blocked_terms: tuple[str, ...] = ENGLISH_BLOCKED_TERMS + NEPALI_BLOCKED_TERMS
    max_message_length: int = 2_000
    max_filter_input: int = 2_000
    message_burst_limit: int = 5
    message_burst_window: float = 5.0
    messages_per_minute: int = 40
    minute_window: float = 60.0
    duplicate_limit: int = 5
    duplicate_window: float = 60.0
    connection_limit: int = 20
    connection_window: float = 60.0
    cooldown_after_rejections: int = 3
    cooldown_rejection_window: float = 60.0
    cooldown_duration: float = 60.0
    violation_window: float = 30 * 24 * 60 * 60
    # (minimum violations in the rolling window, ban duration)
    ban_escalation: tuple[tuple[int, float], ...] = (
        (2, 10 * 60),
        (3, 10 * 60 * 60),
        (4, 14 * 24 * 60 * 60),
    )
    extended_ban_duration: float | None = 14 * 24 * 60 * 60
    suspicious_score_threshold: float = 6.0
    suspicious_obfuscation_weight: float = 2.0
    suspicious_repeated_chars_weight: float = 1.0
    suspicious_rate_rejection_weight: float = 1.0
    suspicious_blocked_attempt_weight: float = 2.0
    suspicion_decay_window: float = 24 * 60 * 60
    retention_seconds: float = 30 * 24 * 60 * 60
    cleanup_interval: float = 60 * 60
    busy_timeout_ms: int = 5_000
    trusted_proxy_networks: tuple[str, ...] = ()

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> "ModerationConfig":
        """Read deployment-safe settings; malformed numeric values use defaults."""

        def terms(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
            value = environ.get(name)
            if value is None:
                return default
            return tuple(part.strip() for part in value.split(",") if part.strip())

        def number(name: str, default: int) -> int:
            try:
                value = int(environ.get(name, default))
                return value if value > 0 else default
            except (TypeError, ValueError):
                return default

        default = cls()
        proxies = tuple(
            value.strip()
            for value in environ.get("ONLINEWSTRANGERS_TRUSTED_PROXIES", "").split(",")
            if value.strip()
        )
        return cls(
            warning_terms=terms("ONLINEWSTRANGERS_WARNING_TERMS", default.warning_terms),
            blocked_terms=terms("ONLINEWSTRANGERS_BLOCKED_TERMS", default.blocked_terms),
            max_message_length=number(
                "ONLINEWSTRANGERS_MAX_MESSAGE_LENGTH", default.max_message_length
            ),
            max_filter_input=number("ONLINEWSTRANGERS_MAX_FILTER_INPUT", default.max_filter_input),
            message_burst_limit=number("ONLINEWSTRANGERS_BURST_LIMIT", default.message_burst_limit),
            messages_per_minute=number(
                "ONLINEWSTRANGERS_MESSAGES_PER_MINUTE", default.messages_per_minute
            ),
            duplicate_limit=number("ONLINEWSTRANGERS_DUPLICATE_LIMIT", default.duplicate_limit),
            connection_limit=number("ONLINEWSTRANGERS_CONNECTION_LIMIT", default.connection_limit),
            trusted_proxy_networks=proxies,
        )


@dataclass(frozen=True)
class FilterResult:
    """Content-only filtering result; it never retains the original text."""

    blocked: bool = False
    warning: bool = False
    rule_kind: str | None = None
    obfuscated: bool = False
    repeated_characters: bool = False
    mixed_script: bool = False

    @property
    def suspicious(self) -> bool:
        return self.obfuscated or self.repeated_characters or self.mixed_script


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    retry_after: float = 0.0
    reason: str | None = None
    cooldown: bool = False


@dataclass(frozen=True)
class ModerationDecision:
    """Structured outcome returned to the WebSocket integration layer."""

    allowed: bool
    warning: bool = False
    blocked: bool = False
    banned: bool = False
    rate_limited: bool = False
    reason: str | None = None
    retry_after: float = 0.0
    violation_count: int = 0
    review_required: bool = False


@dataclass(frozen=True)
class ViolationResult:
    count: int
    banned_until: float | None
    review_required: bool


_HOMOGLYPHS = str.maketrans(
    {
        # Deliberately small, common Greek/Cyrillic confusables. Ordinary non-Latin
        # writing is not broadly rewritten or marked suspicious.
        "а": "a",
        "А": "a",
        "α": "a",
        "Α": "a",
        "е": "e",
        "Е": "e",
        "ε": "e",
        "Ε": "e",
        "о": "o",
        "О": "o",
        "ο": "o",
        "Ο": "o",
        "р": "p",
        "Р": "p",
        "ρ": "p",
        "Ρ": "p",
        "с": "c",
        "С": "c",
        "ϲ": "c",
        "х": "x",
        "Х": "x",
        "χ": "x",
        "Χ": "x",
        "у": "y",
        "У": "y",
        "γ": "y",
        "і": "i",
        "І": "i",
        "ι": "i",
        "Ι": "i",
        "ј": "j",
        "Ј": "j",
        "ѕ": "s",
        "Ѕ": "s",
        "Ь": "b",
        "Β": "b",
        "һ": "h",
        "Н": "h",
        "η": "h",
        "к": "k",
        "Κ": "k",
        "м": "m",
        "М": "m",
        "μ": "m",
        "т": "t",
        "Т": "t",
        "τ": "t",
        "в": "b",
        "В": "b",
    }
)
_REPEATED_ASCII = re.compile(r"([a-z])\1{3,}")


def canonicalize_ip(value: str) -> str:
    """Return canonical IPv4/IPv6; IPv4-mapped IPv6 shares the IPv4 bucket."""

    try:
        address = ipaddress.ip_address(value.strip())
    except (ValueError, AttributeError) as exc:
        raise ValueError("invalid IP address") from exc
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address)


def _trusted_networks(values: Sequence[str]) -> tuple[ipaddress._BaseNetwork, ...]:
    networks: list[ipaddress._BaseNetwork] = []
    for value in values:
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            # Invalid deployment settings never broaden proxy trust.
            continue
    return tuple(networks)


def resolve_client_ip(
    peer_ip: str,
    headers: Mapping[str, str] | None = None,
    trusted_proxy_networks: Sequence[str] = (),
) -> str:
    """Resolve client IP, trusting X-Forwarded-For only from known proxies."""

    peer = canonicalize_ip(peer_ip)
    networks = _trusted_networks(trusted_proxy_networks)
    if not networks or not any(ipaddress.ip_address(peer) in network for network in networks):
        return peer
    forwarded = next(
        (value for key, value in (headers or {}).items() if key.casefold() == "x-forwarded-for"),
        None,
    )
    if not forwarded:
        return peer
    values = [part.strip() for part in forwarded.split(",")]
    if not values or any(not value for value in values):
        raise ValueError("invalid forwarded address")
    addresses = [canonicalize_ip(value) for value in values]
    # Work backwards through explicitly trusted proxy hops.
    for address in reversed(addresses):
        if not any(ipaddress.ip_address(address) in network for network in networks):
            return address
    return addresses[0]


def _is_word_character(char: str) -> bool:
    return char == "_" or unicodedata.category(char)[0] in {"L", "M", "N"}


def _normalise_for_filter(text: str) -> tuple[str, bool, bool]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    translated = normalized.translate(_HOMOGLYPHS)
    scripts: set[str] = set()
    for char in normalized:
        if not char.isalpha():
            continue
        name = unicodedata.name(char, "")
        if name.startswith("LATIN "):
            scripts.add("latin")
        elif name.startswith("CYRILLIC "):
            scripts.add("cyrillic")
        elif name.startswith("GREEK "):
            scripts.add("greek")
    mixed_script = "latin" in scripts and bool({"cyrillic", "greek"} & scripts)
    # A mixed Latin/Greek/Cyrillic token is a strong, explainable evasion
    # signal. A normal all-Cyrillic sentence is not itself suspicious.
    obfuscated = translated != normalized and mixed_script
    return translated, obfuscated, mixed_script


def _rule_pattern(term: str) -> re.Pattern[str] | None:
    normalized, _, _ = _normalise_for_filter(term)
    tokens = [tok for tok in normalized.split() if tok]
    if not tokens:
        return None
    token_patterns: list[str] = []
    for token in tokens:
        chars = [re.escape(ch) + ("+" if "a" <= ch <= "z" else "") for ch in token]
        # Allows f.u.c.k and f u c k without ignoring word boundaries.
        token_patterns.append(r"(?:[\W_]*?)".join(chars))
    # Phrases require a separator between words so concatenated unrelated words
    # do not accidentally match.
    joined = r"(?:[\W_]+)".join(token_patterns)
    return re.compile(rf"(?<!\w)(?:{joined})(?!\w)")


class MessageFilter:
    """Term matching with conservative punctuation, repetition and homoglyph handling."""

    def __init__(self, warning_terms: Sequence[str], blocked_terms: Sequence[str]) -> None:
        self.warning_rules = tuple(rule for term in warning_terms if (rule := _rule_pattern(term)))
        self.blocked_rules = tuple(rule for term in blocked_terms if (rule := _rule_pattern(term)))

    @staticmethod
    def _matches(text: str, rules: Sequence[re.Pattern[str]]) -> bool:
        for rule in rules:
            for match in rule.finditer(text):
                start, end = match.span()
                if (start == 0 or not _is_word_character(text[start - 1])) and (
                    end == len(text) or not _is_word_character(text[end])
                ):
                    return True
        return False

    def evaluate(self, text: str) -> FilterResult:
        normalized, obfuscated, mixed_script = _normalise_for_filter(text)
        repeated = bool(_REPEATED_ASCII.search(normalized))
        # Blocked terms take precedence over warning terms.
        if self._matches(normalized, self.blocked_rules):
            return FilterResult(True, False, "blocked_term", obfuscated, repeated, mixed_script)
        if self._matches(normalized, self.warning_rules):
            return FilterResult(False, True, "warning_term", obfuscated, repeated, mixed_script)
        return FilterResult(
            obfuscated=obfuscated,
            repeated_characters=repeated,
            mixed_script=mixed_script,
        )


def contains_blocked_term(
    text: str,
    terms: tuple[str, ...] = ENGLISH_BLOCKED_TERMS + NEPALI_BLOCKED_TERMS,
) -> bool:
    """Backwards-compatible convenience function for a blocked-term check."""

    return MessageFilter((), terms).evaluate(text).blocked


def contains_warning_term(
    text: str,
    terms: tuple[str, ...] = ENGLISH_WARNING_TERMS + NEPALI_WARNING_TERMS,
) -> bool:
    """Backwards-compatible convenience function for a warning-term check."""

    return MessageFilter(terms, ()).evaluate(text).warning


def _fingerprint(text: str) -> str:
    """Non-reversible normalized duplicate key. Original message text is not stored."""

    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class ModerationStore:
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
            db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)""")
            # Kept as a read-compatible legacy table so an upgrade does
            # not discard pre-existing bans while new records use the
            # normalized moderation_bans table below.
            db.execute("""CREATE TABLE IF NOT EXISTS ip_moderation (
                ip TEXT PRIMARY KEY, violations INTEGER NOT NULL,
                banned_until REAL NOT NULL)""")
            # Preserve the old table and add columns rather than rewriting it.
            db.execute("""CREATE TABLE IF NOT EXISTS message_events (
                id INTEGER PRIMARY KEY, ip TEXT NOT NULL,
                event_type TEXT NOT NULL DEFAULT 'accepted', fingerprint TEXT,
                occurred_at REAL NOT NULL)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(message_events)")}
            if "event_type" not in columns:
                db.execute(
                    "ALTER TABLE message_events ADD COLUMN event_type TEXT NOT NULL DEFAULT 'accepted'"
                )
            if "fingerprint" not in columns:
                db.execute("ALTER TABLE message_events ADD COLUMN fingerprint TEXT")
            # Do not use executescript here: sqlite3 implicitly commits
            # before it runs one, which would weaken migration atomicity.
            for statement in """
                CREATE INDEX IF NOT EXISTS message_events_ip_type_time
                  ON message_events (ip, event_type, occurred_at);
                CREATE INDEX IF NOT EXISTS message_events_ip_fingerprint_time
                  ON message_events (ip, fingerprint, occurred_at);
                CREATE INDEX IF NOT EXISTS message_events_time ON message_events (occurred_at);
                CREATE TABLE IF NOT EXISTS connection_events (
                  id INTEGER PRIMARY KEY, ip TEXT NOT NULL, event_type TEXT NOT NULL, occurred_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS connection_events_ip_type_time
                  ON connection_events (ip, event_type, occurred_at);
                CREATE INDEX IF NOT EXISTS connection_events_time ON connection_events (occurred_at);
                CREATE TABLE IF NOT EXISTS moderation_violations (
                  id INTEGER PRIMARY KEY, ip TEXT NOT NULL, event_type TEXT NOT NULL,
                  reason TEXT NOT NULL, occurred_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS violations_ip_time ON moderation_violations (ip, occurred_at);
                CREATE TABLE IF NOT EXISTS ip_moderation_state (
                  ip TEXT PRIMARY KEY, cooldown_until REAL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS moderation_bans (
                  id INTEGER PRIMARY KEY, ip TEXT NOT NULL, starts_at REAL NOT NULL, ends_at REAL,
                  reason TEXT NOT NULL, source TEXT NOT NULL, created_at REAL NOT NULL,
                  revoked_at REAL, expired_logged_at REAL);
                CREATE INDEX IF NOT EXISTS bans_ip_active ON moderation_bans (ip, revoked_at, ends_at);
                CREATE TABLE IF NOT EXISTS moderation_audit_events (
                  event_id TEXT PRIMARY KEY, ip TEXT NOT NULL, event_type TEXT NOT NULL,
                  reason TEXT NOT NULL, occurred_at REAL NOT NULL, duration REAL,
                  source TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}');
                CREATE INDEX IF NOT EXISTS audit_ip_time ON moderation_audit_events (ip, occurred_at);
                CREATE INDEX IF NOT EXISTS audit_time ON moderation_audit_events (occurred_at);
                CREATE TABLE IF NOT EXISTS suspicion_scores (
                  ip TEXT PRIMARY KEY, score REAL NOT NULL, updated_at REAL NOT NULL);
            """.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (?, ?)", (1, self.clock()))

    @staticmethod
    def _metadata(metadata: Mapping[str, Any] | None) -> str:
        return json.dumps(metadata or {}, sort_keys=True, separators=(",", ":"), default=str)

    def _audit(
        self,
        db: sqlite3.Connection,
        ip: str,
        event_type: str,
        reason: str,
        now: float,
        *,
        duration: float | None = None,
        source: str = "automatic",
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        db.execute(
            """INSERT INTO moderation_audit_events
            (event_id, ip, event_type, reason, occurred_at, duration, source, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                ip,
                event_type,
                reason,
                now,
                duration,
                source,
                self._metadata(metadata),
            ),
        )

    def _expire_bans(self, db: sqlite3.Connection, ip: str, now: float) -> None:
        rows = db.execute(
            """SELECT id, starts_at, ends_at FROM moderation_bans
            WHERE ip = ? AND revoked_at IS NULL AND ends_at IS NOT NULL
              AND ends_at <= ? AND expired_logged_at IS NULL""",
            (ip, now),
        ).fetchall()
        for row in rows:
            db.execute(
                "UPDATE moderation_bans SET expired_logged_at = ? WHERE id = ?", (now, row["id"])
            )
            self._audit(
                db,
                ip,
                "ban_expired",
                "temporary_ban_expired",
                now,
                duration=float(row["ends_at"]) - float(row["starts_at"]),
            )

    def _active_ban_until(self, db: sqlite3.Connection, ip: str, now: float) -> float | None:
        self._expire_bans(db, ip, now)
        row = db.execute(
            """SELECT SUM(CASE WHEN ends_at IS NULL THEN 1 ELSE 0 END) AS permanent_count,
            MAX(ends_at) AS latest_end FROM moderation_bans
            WHERE ip = ? AND revoked_at IS NULL AND (ends_at IS NULL OR ends_at > ?)""",
            (ip, now),
        ).fetchone()
        active = (
            float("inf")
            if row["permanent_count"]
            else (float(row["latest_end"]) if row["latest_end"] is not None else None)
        )
        # Old installations used this table. Keep its records intact and honour
        # an unexpired legacy ban during upgrade.
        legacy = db.execute("SELECT banned_until FROM ip_moderation WHERE ip = ?", (ip,)).fetchone()
        if legacy is not None and float(legacy["banned_until"]) > now:
            active = max(active or 0.0, float(legacy["banned_until"]))
        return active

    def active_ban_until(self, ip: str) -> float | None:
        ip = self._canonical_ip(ip)
        now = self.clock()
        with self._write() as db:
            return self._active_ban_until(db, ip, now)

    def _cooldown_until(self, db: sqlite3.Connection, ip: str, now: float) -> float | None:
        row = db.execute(
            "SELECT cooldown_until FROM ip_moderation_state WHERE ip = ?", (ip,)
        ).fetchone()
        if row and row["cooldown_until"] is not None and float(row["cooldown_until"]) > now:
            return float(row["cooldown_until"])
        return None

    def _set_cooldown(self, db: sqlite3.Connection, ip: str, until: float, now: float) -> None:
        db.execute(
            """INSERT INTO ip_moderation_state (ip, cooldown_until, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(ip) DO UPDATE SET cooldown_until = MAX(COALESCE(cooldown_until, 0), excluded.cooldown_until),
                updated_at = excluded.updated_at""",
            (ip, until, now),
        )

    def _score(
        self,
        db: sqlite3.Connection,
        ip: str,
        weight: float,
        reason: str,
        now: float,
    ) -> tuple[float, bool]:
        row = db.execute(
            "SELECT score, updated_at FROM suspicion_scores WHERE ip = ?", (ip,)
        ).fetchone()
        if row is None:
            previous = 0.0
        else:
            elapsed = max(0.0, now - float(row["updated_at"]))
            previous = max(0.0, float(row["score"]) - elapsed / self.config.suspicion_decay_window)
        score = previous + weight
        db.execute(
            """INSERT INTO suspicion_scores (ip, score, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(ip) DO UPDATE SET score = excluded.score, updated_at = excluded.updated_at""",
            (ip, score, now),
        )
        review = score >= self.config.suspicious_score_threshold
        self._audit(
            db,
            ip,
            "suspicious_behavior",
            reason,
            now,
            metadata={"weight": weight, "score": round(score, 3), "review_required": review},
        )
        return score, review

    def record_suspicion(self, ip: str, result: FilterResult) -> bool:
        ip = self._canonical_ip(ip)
        signals: list[tuple[float, str]] = []
        if result.obfuscated or result.mixed_script:
            signals.append((self.config.suspicious_obfuscation_weight, "character_obfuscation"))
        if result.repeated_characters:
            signals.append((self.config.suspicious_repeated_chars_weight, "repeated_characters"))
        if not signals:
            return False
        now = self.clock()
        review = False
        with self._write() as db:
            for weight, reason in signals:
                _, reached = self._score(db, ip, weight, reason, now)
                review = review or reached
        return review

    def _record_rejection(
        self,
        db: sqlite3.Connection,
        table: str,
        ip: str,
        event_type: str,
        now: float,
        fingerprint: str | None = None,
    ) -> float | None:
        if table == "message_events":
            db.execute(
                "INSERT INTO message_events (ip, event_type, fingerprint, occurred_at) VALUES (?, ?, ?, ?)",
                (ip, event_type, fingerprint, now),
            )
            count = db.execute(
                """SELECT COUNT(*) AS count FROM message_events
                WHERE ip = ? AND event_type LIKE '%rejected' AND occurred_at > ?""",
                (ip, now - self.config.cooldown_rejection_window),
            ).fetchone()["count"]
        else:
            db.execute(
                "INSERT INTO connection_events (ip, event_type, occurred_at) VALUES (?, ?, ?)",
                (ip, event_type, now),
            )
            count = db.execute(
                """SELECT COUNT(*) AS count FROM connection_events
                WHERE ip = ? AND event_type LIKE '%rejected' AND occurred_at > ?""",
                (ip, now - self.config.cooldown_rejection_window),
            ).fetchone()["count"]
        existing_cooldown = self._cooldown_until(db, ip, now)
        if existing_cooldown is not None:
            # Rejected retries are recorded, but cannot prolong an existing
            # cooldown merely by hammering the endpoint.
            return existing_cooldown
        if count < self.config.cooldown_after_rejections:
            return None
        until = now + self.config.cooldown_duration
        self._set_cooldown(db, ip, until, now)
        self._score(
            db,
            ip,
            self.config.suspicious_rate_rejection_weight,
            "repeated_rate_limit_rejections",
            now,
        )
        self._audit(
            db,
            ip,
            "cooldown",
            "repeated_rate_limit_rejections",
            now,
            duration=self.config.cooldown_duration,
        )
        return until

    @staticmethod
    def _retry_after(hits: Sequence[sqlite3.Row], limit: int, window: float, now: float) -> float:
        return max(0.0, window - (now - float(hits[-limit]["occurred_at"])))

    def check_message(self, ip: str, text: str) -> RateLimitResult:
        """Atomically check and persist successful or rejected message attempts."""

        ip = self._canonical_ip(ip)
        now, fingerprint = self.clock(), _fingerprint(text)
        with self._write() as db:
            cooldown = self._cooldown_until(db, ip, now)
            if cooldown is not None:
                self._record_rejection(
                    db, "message_events", ip, "cooldown_rejected", now, fingerprint
                )
                remaining = max(0.0, cooldown - now)
                self._audit(
                    db, ip, "rate_limit_rejection", "cooldown_active", now, duration=remaining
                )
                return RateLimitResult(False, remaining, "cooldown", True)
            earliest = now - max(self.config.minute_window, self.config.duplicate_window)
            hits = db.execute(
                """SELECT occurred_at FROM message_events WHERE ip = ? AND event_type = 'accepted'
                AND occurred_at > ? ORDER BY occurred_at""",
                (ip, earliest),
            ).fetchall()
            burst = [
                row
                for row in hits
                if float(row["occurred_at"]) > now - self.config.message_burst_window
            ]
            duplicate = db.execute(
                """SELECT occurred_at FROM message_events WHERE ip = ? AND event_type = 'accepted'
                AND fingerprint = ? AND occurred_at > ? ORDER BY occurred_at""",
                (ip, fingerprint, now - self.config.duplicate_window),
            ).fetchall()
            wait, reason = 0.0, None
            if len(burst) >= self.config.message_burst_limit:
                wait, reason = (
                    self._retry_after(
                        burst,
                        self.config.message_burst_limit,
                        self.config.message_burst_window,
                        now,
                    ),
                    "burst",
                )
            if len(hits) >= self.config.messages_per_minute:
                candidate = self._retry_after(
                    hits, self.config.messages_per_minute, self.config.minute_window, now
                )
                if candidate >= wait:
                    wait, reason = candidate, "per_minute"
            if len(duplicate) >= self.config.duplicate_limit:
                candidate = self._retry_after(
                    duplicate, self.config.duplicate_limit, self.config.duplicate_window, now
                )
                if candidate >= wait:
                    wait, reason = candidate, "duplicate"
            if wait > 0:
                event_type = "duplicate_rejected" if reason == "duplicate" else "rate_rejected"
                cooldown_until = self._record_rejection(
                    db, "message_events", ip, event_type, now, fingerprint
                )
                retry = max(
                    wait, max(0.0, (cooldown_until - now)) if cooldown_until is not None else 0.0
                )
                self._audit(
                    db,
                    ip,
                    "duplicate_message_rejection"
                    if reason == "duplicate"
                    else "rate_limit_rejection",
                    reason or "rate_limit",
                    now,
                    duration=retry,
                )
                return RateLimitResult(False, retry, reason, cooldown_until is not None)
            db.execute(
                "INSERT INTO message_events (ip, event_type, fingerprint, occurred_at) VALUES (?, 'accepted', ?, ?)",
                (ip, fingerprint, now),
            )
            self._maybe_cleanup(db, now)
            return RateLimitResult(True)

    def check_message_rate_limit(self, ip: str) -> float:
        """Legacy rate API, retaining compatibility without duplicate detection."""

        ip = self._canonical_ip(ip)
        now = self.clock()
        with self._write() as db:
            cooldown = self._cooldown_until(db, ip, now)
            if cooldown is not None:
                return max(0.0, cooldown - now)
            hits = db.execute(
                """SELECT occurred_at FROM message_events WHERE ip = ? AND event_type = 'accepted'
                AND occurred_at > ? ORDER BY occurred_at""",
                (ip, now - self.config.minute_window),
            ).fetchall()
            burst = [
                row
                for row in hits
                if float(row["occurred_at"]) > now - self.config.message_burst_window
            ]
            wait = 0.0
            if len(burst) >= self.config.message_burst_limit:
                wait = self._retry_after(
                    burst, self.config.message_burst_limit, self.config.message_burst_window, now
                )
            if len(hits) >= self.config.messages_per_minute:
                wait = max(
                    wait,
                    self._retry_after(
                        hits, self.config.messages_per_minute, self.config.minute_window, now
                    ),
                )
            if wait:
                self._record_rejection(db, "message_events", ip, "rate_rejected", now)
                return wait
            db.execute(
                "INSERT INTO message_events (ip, event_type, occurred_at) VALUES (?, 'accepted', ?)",
                (ip, now),
            )
            self._maybe_cleanup(db, now)
            return 0.0

    def check_connection(self, ip: str) -> RateLimitResult:
        """Persistently rate-limit WebSocket/session creation."""

        ip = self._canonical_ip(ip)
        now = self.clock()
        with self._write() as db:
            cooldown = self._cooldown_until(db, ip, now)
            if cooldown is not None:
                self._record_rejection(db, "connection_events", ip, "cooldown_rejected", now)
                remaining = max(0.0, cooldown - now)
                self._audit(
                    db,
                    ip,
                    "rate_limit_rejection",
                    "connection_cooldown_active",
                    now,
                    duration=remaining,
                )
                return RateLimitResult(False, remaining, "connection_cooldown", True)
            hits = db.execute(
                """SELECT occurred_at FROM connection_events WHERE ip = ? AND event_type = 'accepted'
                AND occurred_at > ? ORDER BY occurred_at""",
                (ip, now - self.config.connection_window),
            ).fetchall()
            if len(hits) >= self.config.connection_limit:
                wait = self._retry_after(
                    hits, self.config.connection_limit, self.config.connection_window, now
                )
                cooldown_until = self._record_rejection(
                    db, "connection_events", ip, "rate_rejected", now
                )
                retry = max(
                    wait, max(0.0, (cooldown_until - now)) if cooldown_until is not None else 0.0
                )
                self._audit(db, ip, "rate_limit_rejection", "connection_limit", now, duration=retry)
                return RateLimitResult(False, retry, "connection", cooldown_until is not None)
            db.execute(
                "INSERT INTO connection_events (ip, event_type, occurred_at) VALUES (?, 'accepted', ?)",
                (ip, now),
            )
            self._maybe_cleanup(db, now)
            return RateLimitResult(True)

    def _ban_duration(self, count: int) -> float | None:
        rules = sorted(self.config.ban_escalation)
        if rules and count > rules[-1][0]:
            return self.config.extended_ban_duration
        duration: float | None = None
        for minimum, candidate in rules:
            if count >= minimum:
                duration = candidate
        return duration

    def _apply_ban(
        self,
        db: sqlite3.Connection,
        ip: str,
        now: float,
        duration: float | None,
        reason: str,
        source: str,
    ) -> float | None:
        active, candidate = (
            self._active_ban_until(db, ip, now),
            (None if duration is None else now + duration),
        )
        # Never silently shorten an active longer or permanent ban.
        if active == float("inf") or (
            candidate is not None and active is not None and active >= candidate
        ):
            return active
        db.execute(
            """INSERT INTO moderation_bans (ip, starts_at, ends_at, reason, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (ip, now, candidate, reason, source, now),
        )
        event_type = (
            "permanent_ban"
            if candidate is None
            else ("manual_ban" if source == "manual" else "temporary_ban")
        )
        self._audit(db, ip, event_type, reason, now, duration=duration, source=source)
        return float("inf") if candidate is None else candidate

    def record_violation(self, ip: str, reason: str = "content_policy") -> tuple[int, float | None]:
        result = self.record_violation_detail(ip, reason)
        return result.count, result.banned_until

    def record_violation_detail(
        self,
        ip: str,
        reason: str = "content_policy",
        message_fingerprint: str | None = None,
    ) -> ViolationResult:
        ip = self._canonical_ip(ip)
        now = self.clock()
        with self._write() as db:
            if message_fingerprint is not None:
                # Record the rejected attempt separately without retaining its
                # text. Blocked content must never consume an accepted slot.
                db.execute(
                    """INSERT INTO message_events (ip, event_type, fingerprint, occurred_at)
                    VALUES (?, 'content_rejected', ?, ?)""",
                    (ip, message_fingerprint, now),
                )
            db.execute(
                """INSERT INTO moderation_violations (ip, event_type, reason, occurred_at)
                VALUES (?, 'content_violation', ?, ?)""",
                (ip, reason, now),
            )
            count = int(
                db.execute(
                    "SELECT COUNT(*) AS count FROM moderation_violations WHERE ip = ? AND occurred_at > ?",
                    (ip, now - self.config.violation_window),
                ).fetchone()["count"]
            )
            self._audit(
                db,
                ip,
                "blocked_message" if reason == "blocked_term" else "warning_issued",
                reason,
                now,
            )
            _, review = self._score(
                db,
                ip,
                self.config.suspicious_blocked_attempt_weight,
                "moderation_violation",
                now,
            )
            duration = self._ban_duration(count)
            banned_until = (
                self._apply_ban(db, ip, now, duration, reason, "automatic")
                if duration is not None
                else None
            )
            self._maybe_cleanup(db, now)
            manual_review = bool(self.config.ban_escalation) and (
                count > max(minimum for minimum, _ in self.config.ban_escalation)
                and self.config.extended_ban_duration is None
            )
            return ViolationResult(count, banned_until, review or manual_review)

    def manual_ban(self, ip: str, reason: str, duration: float | None = None) -> float | None:
        """Apply an explicit manual temporary or permanent ban."""

        if duration is not None and duration <= 0:
            raise ValueError("ban duration must be positive")
        ip = self._canonical_ip(ip)
        now = self.clock()
        with self._write() as db:
            return self._apply_ban(db, ip, now, duration, reason, "manual")

    def manual_unban(self, ip: str, reason: str = "manual_unban") -> None:
        """Revoke active bans while preserving their historical rows."""

        ip = self._canonical_ip(ip)
        now = self.clock()
        with self._write() as db:
            db.execute(
                """UPDATE moderation_bans SET revoked_at = ? WHERE ip = ? AND revoked_at IS NULL
                AND (ends_at IS NULL OR ends_at > ?)""",
                (now, ip, now),
            )
            # Retain legacy row but ensure it no longer enforces a ban.
            db.execute("UPDATE ip_moderation SET banned_until = ? WHERE ip = ?", (now, ip))
            self._audit(db, ip, "manual_unban", reason, now, source="manual")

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
