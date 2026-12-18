from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence

from .config import (
    ENGLISH_BLOCKED_TERMS,
    ENGLISH_WARNING_TERMS,
    NEPALI_BLOCKED_TERMS,
    NEPALI_WARNING_TERMS,
)
from .models import FilterResult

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
