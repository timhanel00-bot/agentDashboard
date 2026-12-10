MIGRATIONS = [
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        ord INTEGER NOT NULL DEFAULT 0,
        data TEXT NOT NULL
    );
    """,
]

BACKUP = {"projects": ("graph", "id = :project")}
