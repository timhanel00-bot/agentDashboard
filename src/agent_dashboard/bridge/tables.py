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
    """
    CREATE TABLE bridge_mandates (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        machine TEXT NOT NULL,
        state TEXT NOT NULL,
        approved_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE UNIQUE INDEX bridge_mandates_active ON bridge_mandates(agent, machine)
        WHERE state = 'active';
    CREATE TABLE bridge_actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mandate TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX bridge_actions_mandate ON bridge_actions(mandate, id);
    CREATE TABLE bridge_asks (
        agent TEXT NOT NULL,
        unit TEXT NOT NULL,
        state TEXT NOT NULL,
        at TEXT NOT NULL,
        reason TEXT NOT NULL,
        duration TEXT NOT NULL,
        PRIMARY KEY (agent, unit)
    );
    CREATE TABLE bridge_use (
        agent TEXT NOT NULL,
        unit TEXT NOT NULL,
        opened_at TEXT,
        last_call TEXT,
        PRIMARY KEY (agent, unit)
    );
    """,
    """
    CREATE TABLE folder_requests (
        id TEXT PRIMARY KEY,
        project TEXT NOT NULL,
        client TEXT NOT NULL,
        state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX folder_requests_state ON folder_requests(state, created_at);
    """,
]

# Requests of agents and the units they made are left out of backups on purpose: they are about
# the gateway on this host at one moment, which no backup holds. A restored pending request would
# ask the user about a world that is gone, and without ``bridge_made`` agents simply cannot
# remove those environments (the user still can), which is the safe direction. Mandates, what was
# done under them, agents' requests to their holders and the use of open bridges are left out for
# the same reason: a restored agent has no mandate until the user approves one here. So are
# requests for folders: the gateway keeps them and what was granted.
BACKUP = {
    "bridge_offers": (
        "graph",
        "scope = 'project:' || :project OR scope IN (SELECT 'node:' || id FROM nodes "
        "WHERE json_extract(data, '$.project') = :project)",
    ),
    "bridge_requests": None,
    "bridge_made": None,
    "bridge_mandates": None,
    "bridge_actions": None,
    "bridge_asks": None,
    "bridge_use": None,
    "folder_requests": None,
}
BACKUP_GENERAL = {"bridge_names": "1", "bridge_offers": "scope = 'dashboard'"}
