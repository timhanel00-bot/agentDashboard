from __future__ import annotations

import pytest

from agent_dashboard.domain.graph import NodeEndpoint, PortEndpoint
from agent_dashboard.testing import add_agent


class Net:
    """Small helper around services for messaging tests."""

    def __init__(self, services):
        self.s = services
        self.router = services.get("messaging")
        self.fake = services.runtimes.get("fake")

    def agent(self, name, parent=None, **fields):
        # Messages reach running agents only; routing tests treat their agents as running.
        fields.setdefault("state", "idle")
        return add_agent(self.s, name, parent=parent, **fields)

    def group(self, name, parent=None):
        from agent_dashboard.domain.graph import GroupNode
        from agent_dashboard.store import new_id

        group = GroupNode(id=new_id(), name=name, parent=parent)
        return self.s.graph.mutate(lambda st: st.add_node(group))

    def edge(self, a, b, scope=None, channel=None, name=None):
        def ep(x):
            return PortEndpoint(port=x[1]) if isinstance(x, tuple) else NodeEndpoint(node=x)

        edge = self.s.graph.mutate(
            lambda st: st.add_edge(scope, ep(a), ep(b), channel_id=channel, name=name)
        )
        return self.s.graph.load().channels[edge.channel]

    async def start(self, *agents):
        for agent in agents:
            await self.s.sessions.start_agent(agent.id)

    def mailbox(self, agent):
        return self.fake.mailbox_dir(self.s.graph.get_agent(agent.id))

    def inbox(self, agent):
        import json

        folder = self.mailbox(agent) / "inbox"
        return [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]

    def replies(self, agent):
        import json

        folder = self.mailbox(agent) / "replies"
        return {p.stem: json.loads(p.read_text()) for p in folder.glob("*.json")}

    def prompts(self, agent):
        session = self.fake.sessions.get(agent.id)
        return session.prompts if session else []


@pytest.fixture
def net(services):
    return Net(services)
