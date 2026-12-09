"""Control operations behind ``anet bundle`` (PLAN.md 11.7, hand-over by agents).

A manager hands a file bundle over to its own level or to a group or agent in its scope (its
level and below), like the user dropping it there. An agent holding ``repos.manage`` hands over
bundles made by repo commands (``managed_by: repos``). Each entry is checked on its own:

* host paths: managers only, never as a mount (a mount changes the terok project's config,
  which only the user confirms); the path policy applies as for the user;
* repos: the rule of ``repos.share`` (``RepoService.hand_over_refusal``).

Refused entries are reported and the others placed. No operation edits a bundle's paths.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from agent_dashboard.capabilities.operations import Args, Call, operation
from agent_dashboard.capabilities.registry import (
    ControlDenied,
    ControlError,
    effective_capabilities,
)
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.repos.operations import hands_over, level_at
from agent_dashboard.repos.shares import SHARING_LEVEL
from agent_dashboard.sharing.models import Bundle, BundleEntry


class NoArgs(Args):
    pass


class PlaceArgs(Args):
    bundle: str = Field(max_length=120, description="bundle id or name")
    at: str | None = Field(
        None, max_length=200, description="group or agent at your level or below (default: yours)"
    )


def _may_place(call: Call, bundle: Bundle) -> bool:
    caller = call.caller
    if caller.options.manager:
        return True
    return bundle.managed_by == "repos" and "repos.manage" in effective_capabilities(caller)


def _find_bundle(call: Call, ref: str) -> Bundle:
    for bundle in call.service("sharing").bundles.list():
        if ref in (bundle.id, bundle.name):
            return bundle
    raise ControlError(f"no bundle {ref!r}; `anet bundle list` shows them")


def _entry_text(entry: BundleEntry) -> str:
    if entry.repo:
        return f"repo {entry.repo} as {entry.as_ or 'checkout'}" + (
            f" @ {entry.ref}" if entry.ref else ""
        )
    return f"{entry.mode} {entry.name or entry.path}"


@operation(
    "bundles.list",
    None,
    "File bundles you may hand over (managers: all; repos.manage: bundles made by repo commands).",
    NoArgs,
    available=hands_over,
)
async def bundles_list(call: Call, args: NoArgs) -> dict[str, Any]:
    if not hands_over(call.caller):
        raise ControlDenied("only managers and agents holding repos.manage hand bundles over")
    out = [
        {
            "id": b.id,
            "name": b.name,
            "description": b.description,
            "managed_by": b.managed_by,
            "entries": [_entry_text(e) for e in b.entries],
        }
        for b in call.service("sharing").bundles.list()
        if _may_place(call, b)
    ]
    return {"bundles": out}


@operation(
    "bundles.place",
    None,
    "Hand a file bundle over to your level or one below it (--at a group or agent in your "
    "scope). Managers place any bundle; repos.manage places bundles made by repo commands.",
    PlaceArgs,
    available=hands_over,
)
async def bundles_place(call: Call, args: PlaceArgs) -> dict[str, Any]:
    caller = call.caller
    bundle = _find_bundle(call, args.bundle)
    if not _may_place(call, bundle):
        raise ControlDenied(
            f"bundle {bundle.name} was written by the user; only a manager or the user hands it "
            "over (with repos.manage you place bundles made by `anet repo bundle`)"
        )
    level = level_at(call, args.at)
    repos = call.service("repos")
    state = call.services.graph.load()
    project_repos = {r.name: r for r in repos.list(caller.project)}

    def refuse(entry: BundleEntry) -> str | None:
        if entry.repo:
            repo = project_repos.get(entry.repo)
            if repo is None:
                return None  # apply_bundle reports it as missing
            return repos.hand_over_refusal(state, caller, repo, level)
        if not caller.options.manager:
            return "only a manager or the user hands over host paths"
        if entry.mode == "link" and entry.via == "mount":
            return "a mount changes the terok project's config; only the user places it"
        return None

    try:
        result = await call.service("sharing").apply_bundle(
            bundle.id, SHARING_LEVEL[level.kind], level.id, [], ask=False, refuse=refuse
        )
    except (GraphError, NotFound) as exc:
        raise ControlError(f"bundles.place: {exc}") from None
    return {
        "bundle": bundle.id,
        "level": level.model_dump(),
        "placed": [{"name": s.name, "path": s.path} for s in result.shares],
        "errors": result.errors,
    }
