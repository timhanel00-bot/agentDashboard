MIGRATIONS = [
    """
    CREATE TABLE repos (
        id TEXT PRIMARY KEY,
        project TEXT NOT NULL,
        name TEXT NOT NULL,
        data TEXT NOT NULL,
        UNIQUE (project, name)
    );
    CREATE TABLE repo_requests (
        id TEXT PRIMARY KEY,
        repo TEXT NOT NULL,
        project TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX repo_requests_project ON repo_requests(project, created_at);
    CREATE TABLE repo_agents (
        repo TEXT NOT NULL,
        agent TEXT NOT NULL,
        slug TEXT NOT NULL,
        PRIMARY KEY (repo, agent),
        UNIQUE (repo, slug)
    );
    """,
    """
    CREATE TABLE repo_shares (
        id TEXT PRIMARY KEY,
        repo TEXT NOT NULL,
        data TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE repo_change_requests (
        id TEXT PRIMARY KEY,
        repo TEXT NOT NULL,
        project TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX repo_change_requests_project ON repo_change_requests(project, created_at);
    """,
    """
    CREATE TABLE forge_repo_requests (
        id TEXT PRIMARY KEY,
        project TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX forge_repo_requests_project ON forge_repo_requests(project, created_at);
    """,
]

_REPOS = "repo IN (SELECT id FROM repos WHERE project = :project)"
BACKUP = {
    "repos": ("graph", "project = :project"),
    "repo_requests": ("graph", "project = :project"),
    "repo_change_requests": ("graph", "project = :project"),
    "forge_repo_requests": ("graph", "project = :project"),
    "repo_agents": ("graph", _REPOS),
    "repo_shares": ("graph", _REPOS),
}
