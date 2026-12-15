"""Agent CLI config files edited in the dashboard (PLAN.md 9.9, ``files.py``).

``GET /api/cli-config`` lists them; ``GET``/``PUT /api/cli-config/{cli}`` read and save one.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agent_dashboard.cliconfig import files

router = APIRouter(tags=["cli-config"])


class CliConfigFile(BaseModel):
    cli: str
    label: str
    path: str
    container_path: str
    exists: bool
    # Plain JSON; literal secrets shown as "<hidden N>".
    text: str
    # Of the file on disk, to save only over what was read.
    sha: str


class CliConfigEdit(BaseModel):
    text: str
    sha: str


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except files.CliConfigError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.get("/api/cli-config", response_model=list[str])
async def list_cli_configs() -> list[str]:
    return sorted(files.FILES)


@router.get("/api/cli-config/{cli}", response_model=CliConfigFile)
async def get_cli_config(cli: str) -> CliConfigFile:
    return CliConfigFile(**await _call(files.read, cli))


@router.put("/api/cli-config/{cli}", response_model=CliConfigFile)
async def put_cli_config(cli: str, body: CliConfigEdit) -> CliConfigFile:
    return CliConfigFile(**await _call(files.save, cli, body.text, body.sha))
