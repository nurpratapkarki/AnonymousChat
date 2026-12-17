import asyncio

from app.matchmaker import Matchmaker


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.dead = False

    async def send_json(self, frame: dict) -> None:
        if self.dead:
            raise RuntimeError("socket closed")
        self.sent.append(frame)

    def events(self) -> list[str]:
        return [f.get("event") or f["type"] for f in self.sent]


def run(coro):
    return asyncio.run(coro)


def test_first_user_waits():
    async def scenario():
        mm, a = Matchmaker(), FakeSocket()
        await mm.connect(a)
        assert mm.is_waiting(a)
        assert a.events() == ["waiting"]

    run(scenario())


def test_second_user_pairs_with_first():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        assert mm.partner_of(a) is b and mm.partner_of(b) is a
        assert not mm.waiting
        assert a.events() == ["waiting", "connected"]
        assert b.events() == ["connected"]

    run(scenario())


def test_relay_reaches_partner_only():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        assert await mm.relay(a, "hi") is True
        assert b.sent[-1] == {"type": "msg", "text": "hi"}
        assert a.sent[-1]["event"] == "connected"  # sender gets no echo

    run(scenario())


def test_relay_without_partner_sends_notice():
    async def scenario():
        mm, a = Matchmaker(), FakeSocket()
        await mm.connect(a)
        assert await mm.relay(a, "anyone?") is False
        assert a.events()[-1] == "no_partner"

    run(scenario())


def test_typing_reaches_partner_not_sender():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        await mm.typing(a)
        assert b.sent[-1] == {"type": "typing"}
        assert "typing" not in a.events()

    run(scenario())


def test_typing_without_partner_is_dropped():
    async def scenario():
        mm, a = Matchmaker(), FakeSocket()
        await mm.connect(a)
        before = len(a.sent)
        await mm.typing(a)
        assert len(a.sent) == before

    run(scenario())


def test_next_notifies_old_partner_and_requeues():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        await mm.next_partner(a)
        assert b.events()[-1] == "partner_left"
        assert mm.partner_of(b) is None
        assert mm.is_waiting(a)

    run(scenario())


def test_next_matches_with_someone_already_waiting():
    async def scenario():
        mm, a, b, c = Matchmaker(), FakeSocket(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        await mm.connect(c)  # waits
        await mm.next_partner(a)
        assert mm.partner_of(a) is c and mm.partner_of(c) is a
        assert mm.partner_of(b) is None

    run(scenario())


def test_disconnect_notifies_partner_and_is_idempotent():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        await mm.disconnect(a)
        await mm.disconnect(a)
        assert b.events().count("partner_left") == 1
        assert mm.partner_of(b) is None
        assert a not in mm.sockets

    run(scenario())


def test_disconnect_waiting_user_leaves_queue():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.disconnect(a)
        assert not mm.waiting
        await mm.connect(b)
        assert mm.is_waiting(b) and mm.partner_of(b) is None

    run(scenario())


def test_dead_partner_is_cleaned_up_on_relay():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        b.dead = True
        assert await mm.relay(a, "hello?") is False
        assert b not in mm.sockets
        assert a.events()[-1] == "partner_left"
        assert mm.partner_of(a) is None

    run(scenario())


def test_stats_counts_users_pairs_and_waiting():
    async def scenario():
        mm, a, b, c = Matchmaker(), FakeSocket(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        await mm.connect(c)
        s = mm.stats()
        assert (s["online"], s["chatting"], s["waiting"]) == (3, 2, 1)

    run(scenario())


def test_message_counters_and_one_minute_window():
    clock = [0.0]

    async def scenario():
        mm, a, b = Matchmaker(clock=lambda: clock[0]), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.connect(b)
        await mm.relay(a, "one")
        clock[0] = 30.0
        await mm.relay(b, "two")
        s = mm.stats()
        assert s["messages_total"] == 2 and s["messages_per_minute"] == 2
        clock[0] = 70.0
        s = mm.stats()
        assert s["messages_total"] == 2 and s["messages_per_minute"] == 1

    run(scenario())


def test_undelivered_messages_are_not_counted():
    async def scenario():
        mm, a, b = Matchmaker(), FakeSocket(), FakeSocket()
        await mm.connect(a)
        await mm.relay(a, "into the void")       # no partner
        await mm.connect(b)
        b.dead = True
        await mm.relay(a, "to a dead socket")    # delivery fails
        assert mm.stats()["messages_total"] == 0

    run(scenario())