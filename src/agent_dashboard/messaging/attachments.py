"""Files sent with messages (PLAN.md 11.9).

Where they live:

* ``<state>/attachments/<message id>/<index>``: the host's copy, named by position so no name an
  agent chose is ever used as a host path. The user opens attachments from here
  (``GET /api/messages/{id}/files/{index}``). Only the host reads and writes it.
* ``<shared>/agents/<recipient>/files/<message id>-<token>/<name>``: one hard link (a copy
  across file systems) per agent recipient, in the shared folder that recipient sees
  (``SharedFolders.for_agent``, read-only for the agent, ``/agentdash`` in a terok task). The
  ``files/`` folder is ``0711``, so an agent cannot list another agent's files, and the token
  makes the folder name unguessable; the recipient learns the path from its inbox file.

Cleanup: a message's files go when the message goes (``sweep``, after a project was deleted and
at startup), an agent's links go when the agent is deleted, and the host copies are kept below
``total_cap`` bytes by expiring the oldest messages' files first (their names stay listed, marked
``expired``). A message whose files alone exceed the cap is refused.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.messages import Attachment, Message
from agent_dashboard.messaging.mailbox import AttachmentProblem, Mailbox, valid_file_name

log = logging.getLogger(__name__)

# Per-message limit for files on a message without a channel (to the user, a broadcast answer).
DEFAULT_MAX_FILE_MB = 20
# Total size of all stored attachments; the oldest expire first.
TOTAL_CAP_BYTES = 2 * 1000**3
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class OutboxFiles:
    """Files an agent staged in its outbox for one entry (``anet send --file``)."""

    box: Mailbox
    entry_id: str
    names: list[str]


@dataclass
class Staged:
    """Files copied out of a mailbox into the host's staging folder, not yet committed."""

    path: Path
    attachments: list[Attachment]

    @property
    def size(self) -> int:
        return sum(a.size for a in self.attachments)

    def discard(self) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


class AttachmentStore:
    def __init__(self, services: Any) -> None:
        self.services = services
        self.store = services.store
        self.root = services.config.state_dir / "attachments"
        self.total_cap = int(os.environ.get("AGENT_DASHBOARD_ATTACHMENTS_CAP", TOTAL_CAP_BYTES))

    # ------------------------------------------------------------------ paths

    def _message_dir(self, message_id: str) -> Path:
        if not _ID.match(message_id):
            raise ValueError(f"invalid message id {message_id!r}")
        return self.root / message_id

    def _folders(self) -> Any:
        return self.services.extras.get("shared")

    def token(self, message_id: str) -> str | None:
        row = self.store.query_one("SELECT token FROM message_files WHERE message=?", [message_id])
        return row["token"] if row else None

    def host_file(self, message: Message, index: int) -> Path | None:
        if not 0 <= index < len(message.attachments) or message.attachments[index].expired:
            return None
        path = self._message_dir(message.id) / str(index)
        return path if path.is_file() else None

    # ------------------------------------------------------------------ taking files

    def stage(self, files: OutboxFiles, limit: int) -> Staged:
        """Copy staged files out of the sender's mailbox (raises ``AttachmentProblem``)."""
        if limit > self.total_cap:
            limit = self.total_cap
        path = self.root / ".incoming" / secrets.token_hex(8)
        try:
            sizes = files.box.take_files(files.entry_id, files.names, limit, path)
        except BaseException:
            shutil.rmtree(path, ignore_errors=True)
            raise
        attachments = [Attachment(name=n, size=s) for n, s in zip(files.names, sizes, strict=True)]
        return Staged(path=path, attachments=attachments)

    def commit(self, message: Message, staged: Staged, seq: int) -> None:
        """Move staged files to the message's host folder, making room under the cap first."""
        self._make_room(staged.size, keep=message.id)
        target = self._message_dir(message.id)
        os.replace(staged.path, target)
        self.store.execute(
            "INSERT INTO message_files(message, token, size, seq) VALUES(?,?,?,?)",
            [message.id, secrets.token_hex(12), staged.size, seq],
        )

    def check_total(self, size: int) -> None:
        if size > self.total_cap:
            raise AttachmentProblem(
                f"the attachments ({size / 1e6:.1f} MB) are larger than the dashboard keeps in "
                f"total ({self.total_cap / 1e6:.0f} MB)"
            )

    def used(self) -> int:
        row = self.store.query_one(
            "SELECT COALESCE(SUM(size), 0) AS total FROM message_files WHERE size > 0"
        )
        return int(row["total"]) if row else 0

    def _make_room(self, size: int, keep: str) -> None:
        self.check_total(size)
        while self.used() + size > self.total_cap:
            row = self.store.query_one(
                "SELECT message FROM message_files WHERE size > 0 AND message != ? "
                "ORDER BY seq LIMIT 1",
                [keep],
            )
            if row is None:
                break
            self.expire(row["message"])

    def expire(self, message_id: str) -> None:
        """Remove a message's files everywhere but keep their names, marked expired."""
        self._remove_files(message_id)
        self.store.execute("UPDATE message_files SET size=0 WHERE message=?", [message_id])
        row = self.store.query_one("SELECT data FROM messages WHERE id=?", [message_id])
        if row is None:
            return
        message = Message.model_validate_json(row["data"])
        for attachment in message.attachments:
            attachment.expired = True
        from agent_dashboard.store import dumps

        self.store.execute(
            "UPDATE messages SET data=? WHERE id=?",
            [dumps(message.model_dump(mode="json", exclude={"delivery"})), message_id],
        )
        messaging = self.services.extras.get("messaging")
        if messaging is not None:
            self.services.bus.publish("message.delivery", messaging.get(message_id))

    # ------------------------------------------------------------------ delivery

    def deliver(self, message: Message, agent: AgentNode) -> list[dict[str, Any]]:
        """Link the message's files into the recipient's shared folder; returns the inbox
        entries ``{name, size, path}`` (``path`` as the agent sees it, null when expired)."""
        if not message.attachments:
            return []
        token = self.token(message.id)
        folders = self._folders()
        result = [{"name": a.name, "size": a.size, "path": None} for a in message.attachments]
        if token is None or folders is None or any(a.expired for a in message.attachments):
            return result
        try:
            seen = self.services.runtimes.get(agent.runtime).agent_paths(agent).shared
        except Exception:
            log.debug("no agent paths for %s", agent.id, exc_info=True)
            return result
        folder = folders.for_agent(agent)
        files_dir = folder.agents / agent.id / "files"
        target = files_dir / f"{message.id}-{token}"
        try:
            files_dir.mkdir(parents=True, exist_ok=True)
            files_dir.chmod(0o711)
            (folder.agents / agent.id).chmod(0o755)
            target.mkdir(exist_ok=True)
            target.chmod(0o755)
            source = self._message_dir(message.id)
            for index, attachment in enumerate(message.attachments):
                if not valid_file_name(attachment.name):
                    continue
                dest = target / attachment.name
                if not dest.exists():
                    try:
                        os.link(source / str(index), dest)
                    except OSError:
                        shutil.copyfile(source / str(index), dest)
                        dest.chmod(0o644)
                result[index]["path"] = (
                    f"{seen.rstrip('/')}/agents/{agent.id}/files/{message.id}-{token}/"
                    f"{attachment.name}"
                )
        except OSError as exc:
            log.warning("linking files of %s for %s failed: %s", message.id, agent.id, exc)
        return result

    # ------------------------------------------------------------------ cleanup

    def _remove_files(self, message_id: str) -> None:
        token = self.token(message_id)
        shutil.rmtree(self._message_dir(message_id), ignore_errors=True)
        folders = self._folders()
        if token is None or folders is None:
            return
        for folder in folders.all():
            if not folder.agents.is_dir():
                continue
            for agent_dir in folder.agents.iterdir():
                shutil.rmtree(agent_dir / "files" / f"{message_id}-{token}", ignore_errors=True)

    def remove_message(self, message_id: str) -> None:
        self._remove_files(message_id)
        self.store.execute("DELETE FROM message_files WHERE message=?", [message_id])

    def drop_agent(self, agent_id: str) -> None:
        """Remove the links of a deleted agent (in every shared folder: its project is gone)."""
        folders = self._folders()
        if folders is None or not _ID.match(agent_id):
            return
        for folder in folders.all():
            shutil.rmtree(folder.agents / agent_id / "files", ignore_errors=True)

    def sweep(self) -> int:
        """Remove the files of messages that no longer exist, and leftovers of staging."""
        removed = 0
        rows = self.store.query(
            "SELECT f.message FROM message_files f LEFT JOIN messages m ON m.id=f.message "
            "WHERE m.id IS NULL"
        )
        for row in rows:
            self.remove_message(row["message"])
            removed += 1
        if self.root.is_dir():
            known = {r["message"] for r in self.store.query("SELECT message FROM message_files")}
            for path in self.root.iterdir():
                if path.name == ".incoming" or (path.name not in known and _ID.match(path.name)):
                    shutil.rmtree(path, ignore_errors=True)
        return removed
