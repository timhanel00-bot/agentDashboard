"""Which tables belong to a backup. Each package says so next to its tables (``tables.py``)::

    BACKUP = {
        "things": ("graph", "project = :project"),  # section, and the rows of one project
        "log": None,                                # deliberately not in backups
    }
    BACKUP_GENERAL = {"things": "project = ''"}     # rows that belong to no project

Every table must be listed in one of them (``tests/backup`` checks it), so a new table is never
left out of backups by accident. Conditions may use ``:project`` only.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field

import agent_dashboard

PROJECT_NODES = "(SELECT id FROM nodes WHERE json_extract(data, '$.project') = :project)"


@dataclass
class BackupTables:
    # table -> (section, condition)
    project: dict[str, tuple[str, str]] = field(default_factory=dict)
    # table -> condition
    general: dict[str, str] = field(default_factory=dict)
    excluded: set[str] = field(default_factory=set)

    def of(self, sections: set[str]) -> dict[str, str]:
        return {t: cond for t, (section, cond) in self.project.items() if section in sections}


def backup_tables() -> BackupTables:
    found = BackupTables()
    for info in pkgutil.walk_packages(agent_dashboard.__path__, "agent_dashboard."):
        if info.name.rsplit(".", 1)[-1] != "tables":
            continue
        module = importlib.import_module(info.name)
        for table, spec in getattr(module, "BACKUP", {}).items():
            if spec is None:
                found.excluded.add(table)
            else:
                found.project[table] = spec
        found.general.update(getattr(module, "BACKUP_GENERAL", {}))
    return found
