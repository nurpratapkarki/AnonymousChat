from app.moderation import (
    ModerationStore,
    contains_blocked_term,
    contains_warning_term,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_blocked_terms_match_whole_words_case_insensitively():
    assert contains_blocked_term("You're an ASSHOLE!")
    assert not contains_blocked_term("The class is full.")
    assert not contains_blocked_term("I like shiitake mushrooms.")
    assert contains_blocked_term("fuck you")
    assert contains_warning_term("What the FUCK?!")
    assert contains_blocked_term("नमस्ते!", ("नमस्ते",))
    assert not contains_blocked_term("क्", ("क",))


def test_ip_rate_limit_uses_shared_sliding_windows(tmp_path):
    clock = FakeClock()
    store = ModerationStore(tmp_path / "moderation.sqlite3", clock=clock)

    assert [store.check_message_rate_limit("192.0.2.1") for _ in range(5)] == [0] * 5
    assert store.check_message_rate_limit("192.0.2.1") == 5
    assert store.check_message_rate_limit("192.0.2.2") == 0

    clock.now += 5
    assert store.check_message_rate_limit("192.0.2.1") == 0


def test_violation_bans_escalate_and_persist(tmp_path):
    path = tmp_path / "moderation.sqlite3"
    clock = FakeClock()
    store = ModerationStore(path, clock=clock)

    assert store.record_violation("192.0.2.1") == (1, None)
    violations, banned_until = store.record_violation("192.0.2.1")
    assert violations == 2
    assert banned_until == clock.now + 600

    clock.now = banned_until + 1
    reopened = ModerationStore(path, clock=clock)
    assert reopened.active_ban_until("192.0.2.1") is None
    violations, banned_until = reopened.record_violation("192.0.2.1")
    assert violations == 3
    assert banned_until == clock.now + 10 * 60 * 60

    clock.now = banned_until + 1
    violations, banned_until = reopened.record_violation("192.0.2.1")
    assert violations == 4
    assert banned_until == clock.now + 14 * 24 * 60 * 60
