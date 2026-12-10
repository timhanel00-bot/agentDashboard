MIGRATIONS = [
    """
    CREATE TABLE skill_levels (
        scope TEXT PRIMARY KEY,
        skills TEXT NOT NULL
    );
    """,
]

BACKUP = {"skill_levels": ("graph", "scope = 'project:' || :project")}
BACKUP_GENERAL = {"skill_levels": "scope = 'shared'"}
