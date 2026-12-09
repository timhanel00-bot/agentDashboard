"""Skill repository REST API, seeding and sync wiring (PLAN.md sections 6.3 and 8).

Events: ``skill.created``, ``skill.updated``, ``skill.deleted`` (``{name, author}``) and
``skill.synced`` (``{agents}``, after the shared folder was updated).
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response

from agent_dashboard.files.policy import PathPolicy, PathRefused
from agent_dashboard.services import Services, ServicesDep
from agent_dashboard.skills.schemas import (
    EffectiveSkill,
    ImportCandidate,
    ImportOutcome,
    ImportRequest,
    LevelSkills,
    RevertRequest,
    Skill,
    SkillCreate,
    SkillDetail,
    SkillFile,
    SkillRevision,
    SkillUpdate,
    SkillUser,
)
from agent_dashboard.skills.service import SHARED_SCOPE, SkillService, project_scope
from agent_dashboard.skills.store import (
    SOFT_LIMIT_WORDS,
    SkillError,
    SkillInfo,
    SkillNotFound,
    SkillStore,
    read_tree,
    validate_tree,
)

log = logging.getLogger(__name__)
router = APIRouter(tags=["skills"])
USER = "user"


def register(services: Services) -> None:
    service = SkillService(services, SkillStore(services.config.skills_dir))
    services.provide("skills", service)
    services.sessions.instruction_providers.append(service.instruction_provider)
    services.bus.subscribe("node", service.on_node_event)
    services.bus.subscribe("skill", service.on_skill_event)

    def on_project(event) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        if event.type == "project.deleted" and data.get("id"):
            service.drop_level(project_scope(data["id"]))

    services.bus.subscribe("project", on_project)


async def startup(services: Services) -> None:
    service = services.get("skills")
    service.seed_builtins()
    try:
        service.drop_inherited_duplicates()  # older data: base or preset skills listed as own
    except Exception:
        log.exception("cleaning duplicate skill assignments failed")
    service.publish()


@contextlib.contextmanager
def http_errors() -> Iterator[None]:
    try:
        yield
    except SkillNotFound as exc:
        raise HTTPException(404, str(exc).strip("'\"")) from None
    except SkillError as exc:
        raise HTTPException(400, str(exc)) from None


def _service(services: Services) -> SkillService:
    return services.get("skills")


def to_skill(info: SkillInfo) -> Skill:
    files = sorted(info.files, key=lambda f: (f != "SKILL.md", f))
    return Skill(
        name=info.name,
        description=info.description,
        files=files,
        updated_at=info.updated_at,
        revisions=info.revisions,
        words=info.words,
        soft_limit=SOFT_LIMIT_WORDS,
        over_limit=info.words > SOFT_LIMIT_WORDS,
    )


def detail(store: SkillStore, name: str) -> SkillDetail:
    info = to_skill(store.info(name))
    return SkillDetail(**info.model_dump(), content=store.read_file(name, "SKILL.md"))


def stub_skill_md(name: str, description: str) -> str:
    description = description.strip() or f"Describe when to use {name}."
    return (
        f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n"
        "Write the steps an agent follows here.\n"
    )


def publish(services: Services, event: str, name: str, author: str = USER) -> None:
    services.bus.publish(f"skill.{event}", {"name": name, "author": author})


@router.get("/api/skills", response_model=list[Skill])
async def list_skills(services: ServicesDep) -> list[Skill]:
    return [to_skill(i) for i in _service(services).store.list()]


@router.post("/api/skills", response_model=SkillDetail, status_code=201)
async def create_skill(body: SkillCreate, services: ServicesDep) -> SkillDetail:
    store = _service(services).store
    with http_errors():
        if store.exists(body.name):
            raise HTTPException(409, f"skill {body.name!r} already exists")
        changes = dict(body.files)
        changes["SKILL.md"] = body.content or stub_skill_md(body.name, body.description)
        store.update(body.name, changes, author=USER, why=body.why or "created in the dashboard")
        publish(services, "created", body.name)
        return detail(store, body.name)


@router.get("/api/skills/import/scan", response_model=list[ImportCandidate])
async def scan_import(path: str, services: ServicesDep) -> list[ImportCandidate]:
    """List the skills found in a host directory, with whether each is valid and new."""
    store = _service(services).store
    result = []
    for directory in _import_dirs(path, services):
        candidate = ImportCandidate(
            name=directory.name,
            path=str(directory),
            description="",
            valid=False,
            error="",
            exists=False,
            identical=False,
        )
        try:
            files = read_tree(directory)
            candidate.description = validate_tree(directory.name, files)
            candidate.valid = True
            candidate.exists = store.exists(directory.name)
            candidate.identical = candidate.exists and store.files(directory.name) == files
        except (SkillError, OSError) as exc:
            candidate.error = str(exc)
        result.append(candidate)
    return result


def _import_dirs(path: str, services: Services) -> list[Path]:
    """Skill directories at or below a host path, checked by the files package's policy
    (allowed roots, protected locations) on the resolved path, like the path picker."""
    if not Path(path).expanduser().is_absolute():
        raise HTTPException(400, "give an absolute host path")
    pol = PathPolicy.from_env(services.config)
    try:
        root = pol.check(path)
    except PathRefused as exc:
        raise HTTPException(403, str(exc)) from None
    if not root.is_dir():
        raise HTTPException(404, f"{root} is not a directory")
    if (root / "SKILL.md").is_file():
        return [root]
    found = []
    for d in sorted(root.iterdir()):
        if d.name.startswith(".") or d.is_symlink() or not d.is_dir():
            continue
        if pol.allowed(d) is not None and (d / "SKILL.md").is_file():
            found.append(d)
    return found


@router.post("/api/skills/import", response_model=list[ImportOutcome])
async def import_skills(body: ImportRequest, services: ServicesDep) -> list[ImportOutcome]:
    store = _service(services).store
    outcomes = []
    for directory in _import_dirs(body.path, services):
        if body.names and directory.name not in body.names:
            continue
        try:
            name, outcome = store.import_dir(directory, author=USER, overwrite=body.overwrite)
            detail_text = "already in the repository; tick overwrite" if outcome == "exists" else ""
            outcomes.append(ImportOutcome(name=name, outcome=outcome, detail=detail_text))
            if outcome in ("imported", "updated"):
                publish(services, "created" if outcome == "imported" else "updated", name)
        except (SkillError, OSError) as exc:
            outcomes.append(ImportOutcome(name=directory.name, outcome="error", detail=str(exc)))
    return outcomes


@router.get("/api/skills/{name}", response_model=SkillDetail)
async def get_skill(name: str, services: ServicesDep) -> SkillDetail:
    with http_errors():
        return detail(_service(services).store, name)


@router.put("/api/skills/{name}", response_model=SkillDetail)
async def update_skill(name: str, body: SkillUpdate, services: ServicesDep) -> SkillDetail:
    store = _service(services).store
    with http_errors():
        if not store.exists(name):
            raise SkillNotFound(f"unknown skill {name!r}")
        store.update(name, dict(body.files), body.delete, author=USER, why=body.why)
        publish(services, "updated", name)
        return detail(store, name)


@router.delete("/api/skills/{name}", status_code=204)
async def delete_skill(name: str, services: ServicesDep, why: str = "") -> Response:
    with http_errors():
        _service(services).store.delete(name, author=USER, why=why)
    publish(services, "deleted", name)
    return Response(status_code=204)


@router.get("/api/skills/{name}/file", response_model=SkillFile)
async def read_skill_file(name: str, path: str, services: ServicesDep) -> SkillFile:
    with http_errors():
        content = _service(services).store.read_file(name, path)
    return SkillFile(name=name, path=path, content=content)


@router.get("/api/skills/{name}/history", response_model=list[SkillRevision])
async def skill_history(name: str, services: ServicesDep) -> list[SkillRevision]:
    with http_errors():
        return [SkillRevision(**vars(r)) for r in _service(services).store.history(name)]


@router.get("/api/skills/{name}/history/{revision}", response_model=list[SkillFile])
async def skill_revision(name: str, revision: str, services: ServicesDep) -> list[SkillFile]:
    """The text files of the version saved at ``revision`` (empty if the skill did not exist)."""
    with http_errors():
        files = _service(services).store.revision_files(name, revision)
    result = []
    for path, content in sorted(files.items(), key=lambda kv: (kv[0] != "SKILL.md", kv[0])):
        try:
            result.append(SkillFile(name=name, path=path, content=content.decode("utf-8")))
        except UnicodeDecodeError:
            result.append(SkillFile(name=name, path=path, content="(binary file)"))
    return result


@router.post("/api/skills/{name}/revert", response_model=SkillDetail | None)
async def revert_skill(name: str, body: RevertRequest, services: ServicesDep) -> SkillDetail | None:
    """Restore a saved version. Returns null when that version is "did not exist yet"."""
    store = _service(services).store
    with http_errors():
        exists = store.revert(name, body.revision, author=USER, why=body.why)
        publish(services, "updated" if exists else "deleted", name)
        return detail(store, name) if exists else None


@router.get("/api/skills/{name}/usage", response_model=list[SkillUser])
async def skill_usage(name: str, services: ServicesDep) -> list[SkillUser]:
    return _service(services).usage(name)


@router.get("/api/effective-skills/{node_id}", response_model=list[EffectiveSkill])
async def effective_skills(node_id: str, services: ServicesDep) -> list[EffectiveSkill]:
    """Effective skills of an agent or group, each with where it comes from."""
    service = _service(services)
    return service.effective_for(services.graph.load(), node_id)


# ---------------------------------------------------------------------- skill levels (11.3)


@router.get("/api/skill-levels/shared", response_model=LevelSkills)
async def shared_level_skills(services: ServicesDep) -> LevelSkills:
    """Skills every agent of every project gets."""
    return LevelSkills(skills=_service(services).level_skills(SHARED_SCOPE))


@router.put("/api/skill-levels/shared", response_model=LevelSkills)
async def set_shared_level_skills(body: LevelSkills, services: ServicesDep) -> LevelSkills:
    with http_errors():
        return LevelSkills(skills=_service(services).set_level_skills(SHARED_SCOPE, body.skills))


@router.get("/api/skill-levels/project/{project_id}", response_model=LevelSkills)
async def project_level_skills(project_id: str, services: ServicesDep) -> LevelSkills:
    """Skills every agent of the project gets."""
    services.projects.get(project_id)
    return LevelSkills(skills=_service(services).level_skills(project_scope(project_id)))


@router.put("/api/skill-levels/project/{project_id}", response_model=LevelSkills)
async def set_project_level_skills(
    project_id: str, body: LevelSkills, services: ServicesDep
) -> LevelSkills:
    services.projects.get(project_id)
    with http_errors():
        skills = _service(services).set_level_skills(project_scope(project_id), body.skills)
    return LevelSkills(skills=skills)
