MIGRATIONS = [
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        data TEXT NOT NULL
    );
    """,
]

BACKUP_GENERAL = {"settings": "key = 'general'"}
