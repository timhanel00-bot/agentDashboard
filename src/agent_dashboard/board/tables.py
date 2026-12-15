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
    """
    CREATE TABLE board_log (
        id TEXT PRIMARY KEY,
        project TEXT,
        done_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX board_log_done ON board_log(done_at);
    """,
]

# An item on a project's lane belongs with that project's graph; one in To do with none.
# The log book goes with its project; entries of deleted projects with the dashboard.
BACKUP = {
    "board_tasks": ("graph", "project = :project"),
    "board_log": ("graph", "project = :project"),
}
BACKUP_GENERAL = {"board_tasks": "project IS NULL", "board_log": "project IS NULL"}
