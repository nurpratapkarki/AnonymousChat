from __future__ import annotations

from dataclasses import dataclass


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
