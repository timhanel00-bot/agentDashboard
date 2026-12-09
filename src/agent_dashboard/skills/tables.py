MIGRATIONS = [
    """
    CREATE TABLE skill_levels (
        scope TEXT PRIMARY KEY,
        skills TEXT NOT NULL
    );
    """,
]
