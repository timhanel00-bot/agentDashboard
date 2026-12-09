"""Finding 5: an agent's output is budgeted, and two agents talking in a loop are braked
with an attention item; resolving it releases them."""

import pytest

from agent_dashboard.messaging import router as router_module
from agent_dashboard.messaging.models import Refused
from agent_dashboard.testing import add_agent as _add_agent


def add_agent(services, name="agent", parent=None, **fields):
    """Messages reach running agents only: these agents count as running."""
    fields.setdefault("state", "idle")
    return _add_agent(services, name, parent, **fields)


@pytest.fixture
def pair(services):
    a = add_agent(services, "a")
    b = add_agent(services, "b")
    services.graph.mutate(lambda s: s.connect(a.id, b.id))
    router = services.get("messaging")
    now = [1000.0]
    router.clock = lambda: now[0]
    return services, router, a, b, now


def test_send_budget(pair):
    _, router, a, b, now = pair
    for i in range(router_module.SEND_BUDGET):
        router.send(a.id, b.id, f"m{i}")
        now[0] += 0.5  # stays inside the window
        router.release(a.id)  # keep the loop brake out of this test
    with pytest.raises(Refused, match="send budget"):
        router.send(a.id, b.id, "one too many")
    router.send(a.id, "user", "the user is always reachable")
    now[0] += router_module.SEND_WINDOW_S
    router.send(a.id, b.id, "later")


def test_loop_brake_raises_attention_and_is_released(pair):
    services, router, a, b, now = pair
    attention = services.get("attention")
    with pytest.raises(Refused, match="loop brake"):
        for i in range(router_module.LOOP_LIMIT + 2):
            sender, to = (a, b) if i % 2 == 0 else (b, a)
            router.send(sender.id, to.id, f"ping {i}")
            now[0] += 5
    assert router.is_braked(a.id) and router.is_braked(b.id)
    items = [i for i in attention.list(open_only=True) if "loop braked" in i.summary]
    assert {i.agent for i in items} == {a.id, b.id}
    router.send(b.id, "user", "help")  # still allowed
    attention.resolve(next(i.id for i in items if i.agent == a.id))
    assert not router.is_braked(a.id)
    router.send(a.id, b.id, "go on")
    router.send("user", b.id, "carry on")  # the user writing releases too
    assert not router.is_braked(b.id)
