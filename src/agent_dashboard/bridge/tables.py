MIGRATIONS = [
    """
    CREATE TABLE bridge_names (
        bridge TEXT PRIMARY KEY,
        name TEXT NOT NULL
    );
    CREATE TABLE bridge_offers (
        bridge TEXT NOT NULL,
        scope TEXT NOT NULL,
        offered INTEGER NOT NULL,
        PRIMARY KEY (bridge, scope)
    );
    """,
    """
    CREATE TABLE bridge_requests (
        id TEXT PRIMARY KEY,
        project TEXT NOT NULL,
        requested_by TEXT NOT NULL,
        state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX bridge_requests_project ON bridge_requests(project, created_at);
    CREATE TABLE bridge_made (
        unit TEXT PRIMARY KEY,
        request TEXT NOT NULL,
        for_agent TEXT NOT NULL
    );
    """,
]

# Requests of agents and the units they made are left out of backups on purpose: they are about
# the gateway on this host at one moment, which no backup holds. A restored pending request would
# ask the user about a world that is gone, and without ``bridge_made`` agents simply cannot
# remove those environments (the user still can), which is the safe direction.
BACKUP = {
    "bridge_offers": (
        "graph",
        "scope = 'project:' || :project OR scope IN (SELECT 'node:' || id FROM nodes "
        "WHERE json_extract(data, '$.project') = :project)",
    ),
    "bridge_requests": None,
    "bridge_made": None,
}
BACKUP_GENERAL = {"bridge_names": "1", "bridge_offers": "scope = 'dashboard'"}
