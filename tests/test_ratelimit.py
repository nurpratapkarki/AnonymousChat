from app.ratelimit import SlidingWindowLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(rules):
    clock = FakeClock()
    return SlidingWindowLimiter(rules, clock=clock), clock


def test_allows_up_to_limit_then_blocks():
    lim, _ = make(((3, 10.0),))
    assert [lim.check() for _ in range(3)] == [0.0, 0.0, 0.0]
    assert lim.check() > 0


def test_wait_time_is_accurate():
    lim, clock = make(((5, 5.0),))
    for _ in range(5):
        assert lim.check() == 0.0
    clock.now = 2.0
    assert lim.check() == 3.0


def test_window_slides_and_allows_again():
    lim, clock = make(((2, 5.0),))
    assert lim.check() == 0.0
    assert lim.check() == 0.0
    assert lim.check() > 0
    clock.now = 5.0
    assert lim.check() == 0.0


def test_refused_attempts_do_not_extend_the_block():
    lim, clock = make(((2, 5.0),))
    lim.check()
    lim.check()
    for t in (1.0, 2.0, 3.0, 4.0):
        clock.now = t
        assert lim.check() > 0
    clock.now = 5.0
    assert lim.check() == 0.0


def test_every_rule_must_pass():
    lim, clock = make(((3, 1.0), (4, 60.0)))
    for t in (0.0, 0.1, 0.2):
        clock.now = t
        assert lim.check() == 0.0
    clock.now = 0.3
    assert lim.check() > 0          # burst rule
    clock.now = 2.0
    assert lim.check() == 0.0       # 4th in the minute, allowed
    clock.now = 3.0
    assert lim.check() > 0          # sustained rule (4 already in 60s)