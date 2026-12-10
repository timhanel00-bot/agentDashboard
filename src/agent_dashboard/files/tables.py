from agent_dashboard.store.backup import PROJECT_NODES

MIGRATIONS = [
    """
    CREATE TABLE embeds (
        id TEXT PRIMARY KEY,
        target TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX embeds_target ON embeds(target);
    CREATE TABLE embed_placements (
        embed TEXT NOT NULL,
        agent TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (embed, agent)
    );
    CREATE INDEX embed_placements_agent ON embed_placements(agent);
    CREATE TABLE uploads (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    """,
]

BACKUP = {
    "embeds": ("graph", f"target IN {PROJECT_NODES}"),
    "embed_placements": ("graph", f"agent IN {PROJECT_NODES}"),
    "uploads": None,  # not used for anything yet, removed after a day
}
