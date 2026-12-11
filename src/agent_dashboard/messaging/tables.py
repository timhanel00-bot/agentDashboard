MIGRATIONS = [
    """
    CREATE TABLE messages (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT NOT NULL UNIQUE,
        channel TEXT,
        sender TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX messages_channel ON messages(channel, seq);
    CREATE INDEX messages_sender ON messages(sender, seq);
    CREATE TABLE message_recipients (
        message TEXT NOT NULL,
        recipient TEXT NOT NULL,
        state TEXT NOT NULL,
        PRIMARY KEY (message, recipient)
    );
    CREATE INDEX message_recipients_recipient ON message_recipients(recipient, state);
    CREATE TABLE outbox_seen (
        agent TEXT NOT NULL,
        entry TEXT NOT NULL,
        ts TEXT NOT NULL,
        PRIMARY KEY (agent, entry)
    );
    """,
]
# Projects (PLAN.md 11.3): the project a message belongs to (backfilled by the projects service).
MIGRATIONS.append(
    """
    ALTER TABLE messages ADD COLUMN project TEXT NOT NULL DEFAULT '';
    CREATE INDEX messages_project ON messages(project, seq);
    """
)
# Attachments (PLAN.md 11.9): the folder token and total size of each message's files.
MIGRATIONS.append(
    """
    CREATE TABLE message_files (
        message TEXT PRIMARY KEY,
        token TEXT NOT NULL,
        size INTEGER NOT NULL,
        seq INTEGER NOT NULL
    );
    CREATE INDEX message_files_seq ON message_files(seq);
    """
)

# Messages per edge (messaging/traffic.py).
MIGRATIONS.append(
    """
    CREATE TABLE edge_traffic (
        edge TEXT PRIMARY KEY,
        messages INTEGER NOT NULL
    );
    """
)

_MESSAGES = "message IN (SELECT id FROM messages WHERE project = :project)"
BACKUP = {
    "messages": ("messages", "project = :project"),
    "message_recipients": ("messages", _MESSAGES),
    "message_files": ("messages", _MESSAGES),
    "edge_traffic": (
        "graph",
        "edge IN (SELECT e.id FROM edges e JOIN channels c ON c.id = e.channel "
        "WHERE json_extract(c.data, '$.project') = :project)",
    ),
    # Belongs to the mailbox in the agent's container: it must survive an import, or entries
    # still in that mailbox would be sent again.
    "outbox_seen": None,
}
