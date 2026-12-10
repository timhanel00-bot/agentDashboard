"""Backups of projects (see ``backup/service.py`` for the format and what a restore does)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel


class BackupSections(DomainModel):
    """What a backup holds, or what is restored from it."""

    # Agents, groups, channels, project settings, shared files and repository records.
    graph: bool = True
    # Only the session ids: an agent continues its conversation as long as the session files of
    # its CLI are still on this machine.
    chats: bool = True
    # The history the dashboard shows: transcripts, messages with their attachments, attention.
    messages: bool = False
    # Every file in the agents' workspaces, and the project's repository mirrors.
    workspaces: bool = False

    def names(self) -> set[str]:
        return {name for name, on in self.model_dump().items() if on}


class BackupProject(DomainModel):
    id: str
    name: str
    agents: int = 0
    # Whether the project exists in this dashboard, so that a restore replaces it.
    exists: bool = False


class Backup(DomainModel):
    path: str
    name: str
    size: int
    created_at: str
    kind: Literal["all", "project"]
    sections: BackupSections
    projects: list[BackupProject]
    # Made by the dashboard before a restore replaced something.
    automatic: bool = False


class BackupList(DomainModel):
    # Where backups go when no folder is chosen.
    folder: str
    backups: list[Backup]


class BackupJob(DomainModel):
    id: str
    action: Literal["export", "import"]
    # The project whose settings it was started from; null: all projects.
    project: str | None = None
    state: Literal["running", "done", "failed"] = "running"
    step: str = ""
    # Bytes of files read or written so far.
    bytes: int = 0
    # The backup file written or read.
    path: str = ""
    # The automatic backup of what a restore replaced.
    safety_backup: str | None = None
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class BackupExport(DomainModel):
    # One project, or every project with the dashboard-wide settings, skills and presets.
    project: str | None = None
    folder: str | None = None
    sections: BackupSections = Field(default_factory=BackupSections)


class BackupInspect(DomainModel):
    path: str


class BackupImport(DomainModel):
    path: str
    # Restore only this project of the backup.
    project: str | None = None
    # What to restore; sections the backup does not hold are ignored.
    sections: BackupSections = Field(
        default_factory=lambda: BackupSections(messages=True, workspaces=True)
    )
