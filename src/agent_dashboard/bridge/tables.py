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
]

BACKUP = {
    "bridge_offers": (
        "graph",
        "scope = 'project:' || :project OR scope IN (SELECT 'node:' || id FROM nodes "
        "WHERE json_extract(data, '$.project') = :project)",
    ),
}
BACKUP_GENERAL = {"bridge_names": "1", "bridge_offers": "scope = 'dashboard'"}
