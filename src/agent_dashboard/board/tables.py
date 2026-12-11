MIGRATIONS = [
    """
    CREATE TABLE board_tasks (
        id TEXT PRIMARY KEY,
        project TEXT,
        grp TEXT,
        state TEXT NOT NULL,
        ord REAL NOT NULL DEFAULT 0,
        data TEXT NOT NULL
    );
    CREATE INDEX board_tasks_project ON board_tasks(project, state);
    """,
]

# An item on a project's lane belongs with that project's graph; one in To do with none.
BACKUP = {"board_tasks": ("graph", "project = :project")}
BACKUP_GENERAL = {"board_tasks": "project IS NULL"}
