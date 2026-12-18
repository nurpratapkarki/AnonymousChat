from __future__ import annotations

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
