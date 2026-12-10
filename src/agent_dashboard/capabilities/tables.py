MIGRATIONS = [
    """
    CREATE TABLE control_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        agent TEXT NOT NULL,
        operation TEXT NOT NULL,
        args TEXT NOT NULL,
        outcome TEXT NOT NULL,
        detail TEXT NOT NULL
    );
    CREATE INDEX control_audit_agent ON control_audit(agent);
    """,
]

BACKUP = {"control_audit": None}  # a log of this machine
