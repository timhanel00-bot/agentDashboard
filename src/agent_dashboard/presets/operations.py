"""Control operations on presets (PLAN.md 6.2): ``presets.list`` for everyone, and
``presets.create|configure|delete`` with the ``presets.configure`` capability.

A preset holds starting values that a new agent copies; editing one never changes an agent that
exists. Presets serve every project, so only the user grants ``presets.configure``. The rules
are those of ``agents.configure``:

* A preset gets no capability, coordinator role or rank the caller could not hand out itself,
  and no ``spawns`` wider than the caller's own.
* The caller never edits or deletes a preset that already carries more than that (a preset
  with a user-granted capability, a coordinator preset for a plain caller): its instructions
  would steer every agent made from it.
* Manager presets are the user's: the orchestrator is made from one, and a manager made from
  a preset can land at level 0. No agent edits one or makes one.
* Host files, file bundles, the runtime, its options, the agent CLI, model and thinking level
  stay as they are: they reach the host or cost money, and only the user sets them.

Editing a built-in preset saves the user's own version of it, which takes its place; deleting
that version brings the built-in one back.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from agent_dashboard.capabilities.operations import (
    Args,
    Call,
    NoArgs,
    check_grant,
    check_roles,
    operation,
)
from agent_dashboard.capabilities.registry import (
    CAPABILITIES,
    ControlDenied,
    ControlError,
    may_hand_out,
)
from agent_dashboard.domain.ranks import RANKS, TIER_NAMES, rank
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.presets.loader import PresetFile
from agent_dashboard.presets.writer import PresetWrite

# What the operations may change; every other field of the preset stays.
EDITABLE = frozenset(
    {
        "name",
        "description",
        "instructions",
        "skills",
        "capabilities",
        "wake_interval_s",
        "wake_prompt",
        "coordinator",
        "manager",
        "rank",
        "spawns",
        "plan_mode",
    }
)


def _service(call: Call):
    return call.service("presets")


def _find(call: Call, ref: str):
    presets = _service(call)
    found = presets.find(ref)
    if found is None:
        found = next((p for p in presets.all() if p.name.lower() == ref.strip().lower()), None)
    if found is None:
        ids = ", ".join(p.id for p in presets.all())
        raise ControlError(f"unknown preset {ref!r}; available: {ids}")
    return found


def _summary(preset) -> dict[str, Any]:
    return {
        "id": preset.id,
        "name": preset.name,
        "description": preset.description,
        "source": preset.source,
        "overrides_builtin": preset.overrides_builtin,
        "skills": preset.skills,
        "capabilities": preset.capabilities,
        "coordinator": preset.coordinator,
        "manager": preset.manager,
        "rank": preset.rank,
        "spawns": preset.spawns,
        "wake_interval_s": preset.wake_interval_s,
        "plan_mode": preset.plan_mode,
        "instructions_chars": len(preset.instructions),
    }


def _values(preset) -> dict[str, Any]:
    """The preset as ``PresetWrite`` input: what its file sets, nothing it inherits."""
    data = {k: getattr(preset, k) for k in PresetFile.model_fields}
    data["instructions"] = preset.instructions
    if preset.default_cli:
        data.pop("agent_cli")
        data.pop("model")
    if preset.default_thinking:
        data.pop("thinking")
    return data


def _check_holds(call: Call, preset, what: str) -> None:
    """Refuse a preset that carries more than the caller could hand out (module docstring)."""
    caller = call.caller
    if preset.manager:
        raise ControlDenied(
            f"{what}: preset {preset.id!r} makes managers; only the user changes it"
        )
    beyond = sorted(c for c in preset.capabilities if not may_hand_out(caller, c))
    if beyond:
        raise ControlDenied(
            f"{what}: preset {preset.id!r} carries {', '.join(beyond)}, which you could not "
            "hand out; only the user changes it (Presets)"
        )
    if preset.coordinator and caller.options.role == "plain":
        raise ControlDenied(
            f"{what}: preset {preset.id!r} makes coordinators; only a coordinator, a manager or "
            "the user changes it"
        )
    if preset.rank and RANKS[preset.rank] > rank(caller):
        raise ControlDenied(
            f"{what}: preset {preset.id!r} ranks its agents {preset.rank}, above you "
            f"({TIER_NAMES[rank(caller)]})"
        )


class PresetOptions(Args):
    wake_interval_s: int | None = Field(None, ge=0, le=7 * 86400)
    wake_prompt: str | None = Field(None, max_length=8000)
    coordinator: bool | None = None
    manager: bool | None = None
    rank: Literal["worker", "mid", "top"] | None = Field(
        None, description="place of its agents in the chain of command, not above yours"
    )
    spawns: list[str] | None = Field(
        None, max_length=64, description="the only presets its agents may create"
    )
    spawns_any: bool = Field(False, description="lift the spawns limit")
    plan_mode: bool | None = None


class PresetChanges(Args):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=2000)
    instructions: str | None = Field(None, max_length=64_000)
    skills: list[str] | None = Field(None, max_length=64, description="replaces the list")
    add_skills: list[str] | None = Field(None, max_length=64)
    remove_skills: list[str] | None = Field(None, max_length=64)
    capabilities: list[str] | None = Field(None, max_length=64, description="replaces the set")
    options: PresetOptions | None = None


class ConfigureArgs(PresetChanges):
    preset: str = Field(min_length=1, max_length=100, description="preset id or name")


class CreateArgs(PresetChanges):
    name: str = Field(min_length=1, max_length=100)
    copy_of: str | None = Field(
        None, max_length=100, description="preset id or name to start from; default: empty"
    )


class PresetRef(Args):
    preset: str = Field(min_length=1, max_length=100, description="preset id or name")


def _apply(call: Call, data: dict[str, Any], args: PresetChanges, what: str) -> dict[str, Any]:
    """``data`` (``PresetWrite`` input) with ``args`` applied and checked."""
    if args.skills is not None and (args.add_skills or args.remove_skills):
        raise ControlError("give either 'skills' or 'add_skills'/'remove_skills', not both")
    data = dict(data)
    for key in ("name", "description", "instructions"):
        value = getattr(args, key)
        if value is not None:
            data[key] = value
    skills = list(data.get("skills", []))
    if args.skills is not None:
        skills = list(dict.fromkeys(args.skills))
    for skill in args.remove_skills or []:
        if skill in skills:
            skills.remove(skill)
    for skill in args.add_skills or []:
        if skill not in skills:
            skills.append(skill)
    added = set(skills) - set(data.get("skills", []))
    unknown = sorted(s for s in added if not call.service("skills").store.exists(s))
    if unknown:
        raise ControlError(f"unknown skills {unknown}; see `anet ctl skills.list`")
    data["skills"] = skills
    if args.capabilities is not None:
        unknown = sorted(set(args.capabilities) - CAPABILITIES.keys())
        if unknown:
            raise ControlError(f"unknown capabilities {unknown}; known: {sorted(CAPABILITIES)}")
        new = sorted(set(args.capabilities))
        check_grant(call.caller, set(new) - set(data.get("capabilities", [])), what)
        data["capabilities"] = new
    patch = args.options
    if patch is not None:
        if patch.manager:
            raise ControlDenied(f"{what}: only the user makes manager presets (Presets)")
        check_roles(
            call,
            call.state(),
            bool(patch.coordinator) and not data.get("coordinator", False),
            False,
            call.state().level(call.caller.id) + 1,
            what,
        )
        if patch.wake_interval_s is not None:
            if 0 < patch.wake_interval_s < 60:
                raise ControlError("wake_interval_s must be 0 (off) or at least 60")
            data["wake_interval_s"] = patch.wake_interval_s
        for key in ("wake_prompt", "coordinator", "manager", "plan_mode"):
            value = getattr(patch, key)
            if value is not None:
                data[key] = value
        if patch.rank is not None:
            if RANKS[patch.rank] > rank(call.caller):
                raise ControlDenied(f"{what}: you cannot rank agents above yourself")
            data["rank"] = patch.rank
        if patch.spawns is not None or patch.spawns_any:
            if patch.spawns is not None and patch.spawns_any:
                raise ControlError("give either 'spawns' or 'spawns_any', not both")
            own = call.caller.options.spawns
            if own is not None and (patch.spawns is None or set(patch.spawns) - set(own)):
                raise ControlDenied(
                    f"you may create only {', '.join(own) or 'nothing'}, so a preset cannot let "
                    "its agents create more"
                )
            unknown = [p for p in patch.spawns or [] if _service(call).find(p) is None]
            if unknown:
                raise ControlError(f"unknown presets {unknown}")
            data["spawns"] = patch.spawns
    return data


def _write(call: Call, write) -> Any:
    try:
        return write()
    except (GraphError, NotFound, ValueError) as exc:
        raise ControlError(str(exc)) from None


@operation(
    "presets.list",
    None,
    "List the presets new agents are made from: id, name, skills, capabilities, roles.",
    NoArgs,
)
async def presets_list(call: Call, args: NoArgs) -> dict[str, Any]:
    return {"presets": [_summary(p) for p in _service(call).all()]}


@operation("presets.read", None, "One preset in full, with its instructions.", PresetRef)
async def presets_read(call: Call, args: PresetRef) -> dict[str, Any]:
    preset = _find(call, args.preset)
    return _summary(preset) | {
        "instructions": preset.instructions,
        "wake_prompt": preset.wake_prompt,
    }


@operation(
    "presets.create",
    "presets.configure",
    "Create a preset, empty or as a copy of another; new agents can then be made from it.",
    CreateArgs,
)
async def presets_create(call: Call, args: CreateArgs) -> dict[str, Any]:
    data: dict[str, Any] = {"name": args.name}
    if args.copy_of:
        source = _find(call, args.copy_of)
        _check_holds(call, source, "copying it")
        # Everything but what only the user sets (module docstring).
        data = {k: v for k, v in _values(source).items() if k in EDITABLE}
        data["icon"], data["colour"] = source.icon, source.colour
        data["name"] = args.name
    data = _apply(call, data, args, f"preset {args.name!r}")
    preset = _write(call, lambda: _service(call).create(PresetWrite.model_validate(data)))
    return {"created": True} | _summary(preset)


@operation(
    "presets.configure",
    "presets.configure",
    "Change a preset's name, description, instructions, skills, capabilities or options. "
    "Only agents created afterwards get the change.",
    ConfigureArgs,
)
async def presets_configure(call: Call, args: ConfigureArgs) -> dict[str, Any]:
    preset = _find(call, args.preset)
    _check_holds(call, preset, "changing it")
    data = _apply(call, _values(preset), args, f"preset {preset.id!r}")
    body = PresetWrite.model_validate(data)
    updated = _write(call, lambda: _service(call).update(preset.id, body))
    note = (
        "saved as your own version of the built-in preset; presets.delete brings the built-in "
        "one back"
        if preset.source == "builtin"
        else "saved"
    )
    return {"note": note + "; agents that exist keep their settings"} | _summary(updated)


@operation(
    "presets.delete",
    "presets.configure",
    "Delete a user preset (a user's version of a built-in preset: the built-in one comes back). "
    "Agents made from it keep their settings.",
    PresetRef,
)
async def presets_delete(call: Call, args: PresetRef) -> dict[str, Any]:
    preset = _find(call, args.preset)
    _check_holds(call, preset, "deleting it")
    _write(call, lambda: _service(call).delete(preset.id))
    back = _service(call).find(preset.id)
    return {"deleted": preset.id, "builtin_back": back is not None}
