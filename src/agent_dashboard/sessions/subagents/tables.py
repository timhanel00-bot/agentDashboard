from agent_dashboard.store.backup import PROJECT_NODES

MIGRATIONS = [
    """
    CREATE TABLE subagents (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        ref TEXT NOT NULL,
        state TEXT NOT NULL,
        started_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX subagents_agent ON subagents(agent, started_at);
    CREATE UNIQUE INDEX subagents_ref ON subagents(agent, ref);
    """,
]

BACKUP = {"subagents": ("messages", f"agent IN {PROJECT_NODES}")}
