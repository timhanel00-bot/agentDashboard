"""The job preset library: what a Slurm unit's job profile starts from.

The dashboard's own presets are generic and fixed; the user's are stored here and can be
changed. Dropping one on a Slurm unit only proposes a profile: the unit's profiles live in the
machine's computeMCP file, not here.
"""

from __future__ import annotations

import json

from fastapi import HTTPException

from agent_dashboard.bridge.models import JobPreset, JobPresetIn, ProfileOption
from agent_dashboard.store import Store, new_id

BUILTIN = [
    JobPreset(
        id="builtin:short",
        name="Short test",
        profile="short",
        description="A time limit of 30 minutes. Short jobs often start sooner.",
        options=[ProfileOption(key="time", value="00:30:00")],
        builtin=True,
    ),
    JobPreset(
        id="builtin:long",
        name="Long run",
        profile="long",
        description="A time limit of one day. The partition must allow it.",
        options=[ProfileOption(key="time", value="1-00:00:00")],
        builtin=True,
    ),
    JobPreset(
        id="builtin:partition",
        name="Other partition",
        profile="partition",
        description=(
            "Jobs in another partition, for example one with GPUs when the cluster's default "
            "has none. Fill in its name; `sinfo` on the login host lists them."
        ),
        options=[ProfileOption(key="partition", value="")],
        builtin=True,
    ),
    JobPreset(
        id="builtin:cpu-only",
        name="CPU only",
        profile="cpu-only",
        description=(
            "No GPU, for a container that needs none on a machine whose node has GPUs: the "
            "option takes the place of the GPU request. Add a CPU partition when the default "
            "one is not."
        ),
        options=[ProfileOption(key="gpus-per-node", value=0)],
        builtin=True,
    ),
    JobPreset(
        id="builtin:whole-node",
        name="Whole node",
        profile="whole-node",
        description="The node for this job alone (--exclusive).",
        options=[ProfileOption(key="exclusive", value=True)],
        builtin=True,
    ),
]


class JobPresets:
    def __init__(self, store: Store) -> None:
        self.store = store

    def all(self) -> list[JobPreset]:
        rows = self.store.query("SELECT id, data FROM bridge_job_presets ORDER BY rowid")
        own = [JobPreset(id=r["id"], **json.loads(r["data"])) for r in rows]
        return [*BUILTIN, *own]

    def save(self, preset_id: str | None, body: JobPresetIn) -> JobPreset:
        if preset_id is not None:
            if preset_id.startswith("builtin:"):
                raise HTTPException(409, "The dashboard's presets cannot be changed; copy one.")
            if not self.store.query_one("SELECT 1 FROM bridge_job_presets WHERE id=?", [preset_id]):
                raise HTTPException(404, f"there is no job preset {preset_id}")
        preset_id = preset_id or new_id()
        self.store.execute(
            "INSERT OR REPLACE INTO bridge_job_presets(id, data) VALUES(?,?)",
            [preset_id, body.model_dump_json()],
        )
        return JobPreset(id=preset_id, **body.model_dump())

    def delete(self, preset_id: str) -> None:
        if preset_id.startswith("builtin:"):
            raise HTTPException(409, "The dashboard's presets cannot be removed.")
        self.store.execute("DELETE FROM bridge_job_presets WHERE id=?", [preset_id])
