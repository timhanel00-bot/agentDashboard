MIGRATIONS = [
    """
    CREATE TABLE attention (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        kind TEXT NOT NULL,
        summary TEXT NOT NULL,
        created_at TEXT NOT NULL,
        resolved_at TEXT
    );
    CREATE INDEX attention_open ON attention(resolved_at, created_at);
    """,
]
MIGRATIONS.append(
    """
    ALTER TABLE attention ADD COLUMN project TEXT NOT NULL DEFAULT '';
    """
)

BACKUP = {"attention": ("messages", "project = :project")}
