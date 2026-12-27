"""The ``repos`` service (PLAN.md 11.10): repo records, bare mirrors, bundle intake, publishing.

Mirror layout (``<state>/projects/<id>/shared/repos/<name>.git``, read-only for agents)::

    refs/heads/<branch>                  upstream branches, under their own names
    refs/tags/<tag>                      upstream tags
    refs/heads/agents/<slug>/<branch>    work handed in by agents (``anet repo submit``)
    refs/upstream/heads|tags/...         what the last fetch saw (the lease for --force)

Only the host writes the mirror, always through ``git.run``. A fetch rewrites ``refs/upstream``
with ``--prune``, then copies it to ``refs/heads`` and ``refs/tags``; it never touches
``refs/heads/agents/``. A push goes only to the repo's own ``url``, pushes the commit fixed
when the request was made. Deletion requires its own one-time approval.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import logging
import re
import secrets
import shutil
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from agent_dashboard import safefs
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphError, GraphState, NotFound
from agent_dashboard.repos import ci, git, sshkeys
from agent_dashboard.repos.changes import RepoChanges
from agent_dashboard.repos.forgerepos import ForgeRepos
from agent_dashboard.repos.git import GitError
from agent_dashboard.repos.models import (
    ApprovalScope,
    Branch,
    Branches,
    ChangeRequest,
    PublishCommit,
    PublishRequest,
    PublishRoute,
    Repo,
    RepoCreate,
    RepoNewToken,
    RepoPatch,
    RepoShare,
    ShareLevel,
)
from agent_dashboard.repos.shares import SHARING_LEVEL, RepoShares
from agent_dashboard.store import new_id

log = logging.getLogger(__name__)

MAX_BUNDLE_BYTES = 200 * 1000 * 1000
MAX_COMMITS = 20
AGENTS = "agents/"
# Which rule an agent's repo operation goes by (``RepoService.find``): ``see`` the repos it sees,
# ``forge`` what it reads or writes on the forge (``reaches``), ``local`` what changes what other
# agents have in the dashboard (``manages``).
RepoSide = Literal["see", "forge", "local"]
BUNDLE_NAME = "repo.bundle"


class RepoConflict(Exception):
    """The request does not fit the current state (HTTP 409)."""


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:32].strip("-")
    return slug or "agent"


def branch_name(ref_or_name: str) -> str:
    return (
        ref_or_name[len("refs/heads/") :] if ref_or_name.startswith("refs/heads/") else ref_or_name
    )


def _count(commits: list[PublishCommit]) -> str:
    return f"{len(commits)}{'+' if len(commits) >= MAX_COMMITS else ''} commit(s)"


def publish_summary(agent: str, repo: str, req: PublishRequest, protected: bool) -> str:
    """One line on a publish request that leads with what the push does and where."""
    what = {
        "new": "PUSH A NEW BRANCH",
        "fast_forward": "UPDATE a branch (fast-forward)",
        "force": f"FORCE-PUSH (overwrites {_count(req.overwrites)} on the forge)",
        "diverged": "push to a branch that has DIVERGED (refused unless forced)",
    }.get(req.push, "publish")
    where = (
        f"{repo} ({req.forge_host}/{req.forge_project}, {req.role})" if req.forge_project else repo
    )
    if req.delete:
        warning = ""
        if req.role in ("upstream", "unclassified"):
            warning = f"WARNING: {req.role} repository. This affects other users of the forge. "
        return (
            f"{warning}{agent} asks to DELETE forge branch {where}:{req.target} "
            f"at {req.expected_sha}. One-time approval only. "
            f"Reason: {req.reason} [request {req.id}]"
        )
    subjects = "; ".join(c.subject for c in req.commits[:5]) or "no new commits"
    route = f"{branch_name(req.source)} -> {req.target}"
    if req.forge_project:
        project = f"{req.forge_host}/{req.forge_project}"
        route = f"mirror {project}:{branch_name(req.source)} -> forge {project}:{req.target}"
    return (
        f"{agent} asks to {what}: {route}"
        f"{' (protected branch)' if protected else ''} in {where}; "
        f"{_count(req.commits)}: {subjects}. Push only, no pull or merge request is opened."
        + (f" Reason: {req.reason}" if req.reason else "")
        + f" [request {req.id}]"
    )


def default_target(name: str) -> str:
    if name.startswith(AGENTS):
        parts = name.split("/", 2)
        return parts[2] if len(parts) == 3 else name
    return name


class RepoService:
    def __init__(self, services: Any) -> None:
        self.services = services
        self.store = services.store
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self.shares = RepoShares(self)
        self.changes = RepoChanges(self)
        self.forge_repos = ForgeRepos(self)

    # ------------------------------------------------------------------ storage

    def lock(self, repo_id: str) -> asyncio.Lock:
        return self._locks.setdefault(repo_id, asyncio.Lock())

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def changed(self, project_id: str) -> None:
        self.services.bus.publish("repos.changed", {"project_id": project_id})

    def get(self, repo_id: str) -> Repo:
        row = self.store.query_one("SELECT data FROM repos WHERE id=?", [repo_id])
        if row is None:
            raise NotFound(f"unknown repo {repo_id}")
        return self._with_shares(Repo.model_validate_json(row["data"]))

    def _with_shares(self, repo: Repo) -> Repo:
        repo.shares = self.shares.of_repo(repo.id)
        return repo

    def list(self, project_id: str | None = None) -> list[Repo]:
        if project_id is None:
            rows = self.store.query("SELECT data FROM repos ORDER BY project, name")
        else:
            rows = self.store.query(
                "SELECT data FROM repos WHERE project=? ORDER BY name", [project_id]
            )
        return [self._with_shares(Repo.model_validate_json(r["data"])) for r in rows]

    def _save(self, repo: Repo, insert: bool = False) -> Repo:
        data = repo.model_dump_json(exclude={"shares"})
        if insert:
            self.store.execute(
                "INSERT INTO repos(id, project, name, data) VALUES(?,?,?,?)",
                [repo.id, repo.project_id, repo.name, data],
            )
        else:
            self.store.execute(
                "UPDATE repos SET name=?, data=? WHERE id=?", [repo.name, data, repo.id]
            )
        self.changed(repo.project_id)
        return repo

    def _update(self, repo_id: str, **fields: Any) -> Repo:
        repo = self.get(repo_id).model_copy(update=fields)
        return self._save(repo)

    def request(self, request_id: str) -> PublishRequest:
        row = self.store.query_one("SELECT data FROM repo_requests WHERE id=?", [request_id])
        if row is None:
            raise NotFound(f"unknown publish request {request_id}")
        return PublishRequest.model_validate_json(row["data"])

    def requests(self, project_id: str, limit: int = 200) -> list[PublishRequest]:
        rows = self.store.query(
            "SELECT data FROM repo_requests WHERE project=? ORDER BY created_at DESC, rowid DESC "
            "LIMIT ?",
            [project_id, limit],
        )
        return [PublishRequest.model_validate_json(r["data"]) for r in rows]

    def _save_request(self, req: PublishRequest, project_id: str, insert: bool = False) -> None:
        if insert:
            self.store.execute(
                "INSERT INTO repo_requests(id, repo, project, created_at, data) VALUES(?,?,?,?,?)",
                [req.id, req.repo_id, project_id, req.created_at, req.model_dump_json()],
            )
        else:
            self.store.execute(
                "UPDATE repo_requests SET data=? WHERE id=?", [req.model_dump_json(), req.id]
            )
        self.changed(project_id)

    def mirror(self, repo: Repo) -> Path:
        folder = self.services.get("shared").for_project(repo.project_id)
        return folder.root / "repos" / f"{repo.storage_name}.git"

    # ------------------------------------------------------------------ the user's side

    def _check_level(self, project_id: str, level: str | None) -> None:
        if level is None:
            return
        node = self.services.graph.load().nodes.get(level)
        if not isinstance(node, GroupNode) or node.project != project_id:
            raise GraphError(f"level must be a group of the project or null, not {level!r}")

    @staticmethod
    def _check_protected(globs: list[str]) -> list[str]:
        clean = []
        for glob in globs:
            if not isinstance(glob, str) or not glob.strip() or len(glob) > 200:
                raise GraphError(f"invalid protected branch pattern {glob!r}")
            clean.append(glob.strip())
        return clean

    def _check_name(self, project: str, name: str, current: str | None = None) -> None:
        for other in self.list(project):
            if other.id != current and (
                other.name.casefold() == name.casefold()
                or (current is None and other.storage_name == name)
            ):
                raise RepoConflict(
                    f"the project already has a repo named {name}; give another name"
                )

    async def create(self, body: RepoCreate) -> Repo:
        project_id = self.services.projects.resolve(body.project_id)
        try:
            url = git.check_url(body.url.strip())
            name = git.check_name(body.name.strip() if body.name else git.name_from_url(url))
            default = body.default_branch.strip() if body.default_branch else ""
            if default:
                await git.check_branch(default, "default branch")
        except ValueError as exc:
            raise GraphError(str(exc)) from None
        self._check_level(project_id, body.level)
        self._check_name(project_id, name)
        protected = self._check_protected(body.protected) if body.protected is not None else []
        if body.protected is None and default:
            protected = [default]
        ssh_key = self._check_ssh_key(url, body.ssh_key)
        account = self._check_account(body.forge_account)
        token, added = self._token_for(url, body.forge_token, body.new_token)
        repo = Repo(
            id=new_id(),
            project_id=project_id,
            name=name,
            role=body.role,
            url=url,
            default_branch=default,
            level=body.level,
            protected=protected,
            forge_account=account,
            forge_token=token,
            ssh_key=ssh_key,
            status="cloning",
        )
        try:
            self._save(repo, insert=True)
        except Exception:
            self._forget_token(added)
            raise
        self.spawn(self._clone(repo.id, protect_default=body.protected is None))
        return repo

    async def update(self, repo_id: str, patch: RepoPatch) -> Repo:
        repo = self.get(repo_id)
        fields: dict[str, Any] = {}
        given = patch.model_fields_set
        if patch.default_branch is not None:
            try:
                fields["default_branch"] = await git.check_branch(
                    patch.default_branch.strip(), "default branch"
                )
            except ValueError as exc:
                raise GraphError(str(exc)) from None
        if "level" in given:
            self._check_level(repo.project_id, patch.level)
            fields["level"] = patch.level
        if patch.protected is not None:
            fields["protected"] = self._check_protected(patch.protected)
        if "local_path" in given:
            fields["local_path"] = None
            if patch.local_path and patch.local_path.strip():
                from agent_dashboard.localdev.local import check_local  # noqa: PLC0415

                try:
                    fields["local_path"] = str(check_local(patch.local_path.strip()))
                except ValueError as exc:
                    raise GraphError(str(exc)) from None
        for key in ("ci_project", "change_project"):
            if key not in given:
                continue
            fields[key] = None
            value = getattr(patch, key)
            if value and value.strip():
                from agent_dashboard.repos.ci import CiError, check_project  # noqa: PLC0415

                try:
                    fields[key] = check_project(value)
                except CiError as exc:
                    raise GraphError(str(exc)) from None
        if "forge_account" in given:
            fields["forge_account"] = self._check_account(patch.forge_account)
        url = repo.url
        if patch.url is not None and patch.url.strip() and patch.url.strip() != repo.url:
            try:
                url = fields["url"] = git.check_url(patch.url.strip())
            except ValueError as exc:
                raise GraphError(str(exc)) from None
            # What no longer fits the new URL goes: a token of another host, an SSH key when
            # it is no longer SSH.
            if repo.forge_token and "forge_token" not in given and patch.new_token is None:
                try:
                    self._check_token(url, repo.forge_token)
                except GraphError:
                    fields["forge_token"] = None
            if repo.ssh_key and "ssh_key" not in given and sshkeys.ssh_target(url) is None:
                fields["ssh_key"] = None
        if "ssh_key" in given:
            fields["ssh_key"] = self._check_ssh_key(url, patch.ssh_key)
        added = None
        if "forge_token" in given or patch.new_token is not None:
            fields["forge_token"], added = self._token_for(url, patch.forge_token, patch.new_token)
        before = (repo.url, repo.forge_account, repo.forge_token, repo.ssh_key)
        try:
            async with self.lock(repo_id):
                current = self.get(repo_id)
                if patch.name is not None and patch.name != current.name:
                    try:
                        name = git.check_name(patch.name.strip())
                    except ValueError as exc:
                        raise GraphError(str(exc)) from None
                    self._check_name(current.project_id, name, current.id)
                    fields.update(name=name, mirror_name=current.storage_name)
                if patch.role is not None:
                    fields["role"] = patch.role
                elif "url" in fields:
                    fields["role"] = "unclassified"
                if patch.revoke_routes or fields:
                    fields["routes"] = []
                repo = self._update(repo_id, **fields)
                if repo.role != current.role:
                    self._role_decided(repo)
                if "default_branch" in fields and repo.status == "ready":
                    await self._set_head(repo)
        except Exception:
            self._forget_token(added)
            raise
        now = (repo.url, repo.forge_account, repo.forge_token, repo.ssh_key)
        if repo.status == "error" and now != before:
            # Cloning failed, perhaps for want of this way in: try again with it.
            repo = self._update(repo_id, status="cloning", error=None)
            self.spawn(self._clone(repo_id, protect_default=not repo.protected))
        return repo

    @staticmethod
    def _check_account(account: str | None) -> str | None:
        from agent_dashboard.repos.forges import check_account  # noqa: PLC0415

        try:
            return check_account(account)
        except ValueError as exc:
            raise GraphError(str(exc)) from None

    @staticmethod
    def _check_ssh_key(url: str, line: str | None) -> str | None:
        if not line or not line.strip():
            return None
        if sshkeys.ssh_target(url) is None:
            raise GraphError(
                "an SSH key is only for an ssh:// or user@host:path URL; over https git uses a "
                "token"
            )
        try:
            return sshkeys.check_key(line)
        except ValueError as exc:
            raise GraphError(str(exc)) from None

    def _failure(self, repo: Repo, what: str, exc: Exception) -> str:
        error = str(exc).strip()
        hint = self._login_hint(repo, error)
        return f"{what} failed: {error.rstrip('.') + hint if hint else error}"

    def _login_hint(self, repo: Repo, error: str) -> str:
        """Why a forge may have refused: what git logged in with, in the user's words."""
        refused = ("not found", "denied", "authentication", "could not read", "403", "401")
        if not any(word in error.lower() for word in refused):
            return ""
        if sshkeys.ssh_target(repo.url) is not None:
            if repo.ssh_key:
                name = sshkeys.comment(repo.ssh_key) or sshkeys.fingerprint(repo.ssh_key)
                return (
                    f". Over SSH git logged in with the chosen key {name}, never with a token: "
                    "does its account have access?"
                )
            return (
                ". Over SSH git logs in with this machine's SSH keys, never with a token: the "
                "first key the forge knows decides the account. Choose the key in the repo's "
                "settings, or use an https URL with a token"
            )
        if repo.forge_account and not repo.forge_token:
            return f". Git logged in as {repo.forge_account}: does that account have access?"
        if repo.url.startswith("https://") and self.remote(repo)[1] is None:
            return (
                ". Over https git used this machine's credential helper: choose the repo's "
                "account in its settings"
            )
        return ""

    def _token_for(
        self, url: str, token_id: str | None, new: RepoNewToken | None
    ) -> tuple[str | None, str | None]:
        """``(token id the repo uses, id of a token stored just now)``: a stored token of the
        URL's host, or ``new`` stored with the forge tokens (not as the host's default), or
        neither (the host's default)."""
        if new is None:
            return self._check_token(url, token_id), None
        if token_id:
            raise GraphError("choose a stored token or enter a new one, not both")
        from agent_dashboard.repos.forges import tokens  # noqa: PLC0415

        host = self._forge_host(url)
        store = tokens.store()
        if store is None:
            raise GraphError("forge tokens are not available")
        try:
            entry = store.add(host, new.label, new.token, default=False)
        except ValueError as exc:
            raise GraphError(str(exc)) from None
        return entry.id, entry.id

    @staticmethod
    def _forget_token(token_id: str | None) -> None:
        """Undo a token stored for a repo that was then not saved."""
        from agent_dashboard.repos.forges import tokens  # noqa: PLC0415

        if token_id and tokens.store() is not None:
            tokens.store().remove(token_id)

    @staticmethod
    def _forge_host(url: str) -> str:
        try:
            host, _ = ci.forge_project(url)
        except ci.CiError:
            raise GraphError("this repo is not on a forge; it takes no token") from None
        return host.lower()

    @classmethod
    def _check_token(cls, url: str, token_id: str | None) -> str | None:
        """A dashboard token for the host of ``url``, or None (the host's default)."""
        if not token_id:
            return None
        from agent_dashboard.repos.forges import tokens  # noqa: PLC0415

        found = tokens.store().by_id(token_id) if tokens.store() is not None else None
        if found is None:
            raise GraphError(f"no forge token {token_id!r}")
        host = cls._forge_host(url)
        if found.host != host:
            raise GraphError(f"token {found.label} is for {found.host}, the repo is on {host}")
        return found.id

    async def remove(self, repo_id: str) -> None:
        repo = self.get(repo_id)
        for record in repo.shares:
            await self.shares.unshare(record.id)
        async with self.lock(repo_id):
            for req in self.requests(repo.project_id, limit=100000):
                if req.repo_id == repo_id and req.status == "pending":
                    self._resolve_attention(req)
            self.changes.drop_repo(repo_id)
            self._role_items(repo, resolve=True)
            with self.store.tx():
                self.store.execute("DELETE FROM repos WHERE id=?", [repo_id])
                self.store.execute("DELETE FROM repo_requests WHERE repo=?", [repo_id])
                self.store.execute("DELETE FROM repo_agents WHERE repo=?", [repo_id])
            shutil.rmtree(self.mirror(repo), ignore_errors=True)
        self._locks.pop(repo_id, None)
        self.changed(repo.project_id)

    def remove_project(self, project_id: str) -> None:
        self.forge_repos.drop_project(project_id)
        for repo in self.list(project_id):
            self.changes.drop_repo(repo.id)
            with self.store.tx():
                self.store.execute("DELETE FROM repos WHERE id=?", [repo.id])
                self.store.execute("DELETE FROM repo_requests WHERE repo=?", [repo.id])
                self.store.execute("DELETE FROM repo_agents WHERE repo=?", [repo.id])

    async def resume(self) -> None:
        """At startup: clones an earlier run left half done start again."""
        self.changes.resume()
        self.forge_repos.resume()
        for repo in self.list():
            if repo.status == "cloning":
                self.spawn(self._clone(repo.id, protect_default=not repo.protected))

    def restored(self, project_id: str) -> None:
        """After a backup was restored: clone the mirrors it did not bring along."""

        async def bring_back(repo: Repo) -> None:
            if not self.mirror(repo).is_dir():
                self._update(repo.id, status="cloning", error=None)
                await self._clone(repo.id, protect_default=False)
            repo = self.get(repo.id)
            if repo.status == "ready":
                await self.shares.restored(repo)
            self.changed(project_id)

        for repo in self.list():
            if repo.project_id == project_id:
                # Restoring a backup must not reinstate previously revoked consent.
                if repo.routes:
                    repo = self._update(repo.id, routes=[])
                self.spawn(bring_back(repo))

    def _ready(self, repo: Repo) -> Path:
        path = self.mirror(repo)
        if repo.status != "ready" or not path.is_dir():
            raise RepoConflict(
                f"repo {repo.name} is not ready ({repo.status}"
                + (f": {repo.error}" if repo.error else "")
                + ")"
            )
        return path

    # ------------------------------------------------------------------ clone and fetch

    async def _clone(self, repo_id: str, protect_default: bool) -> None:
        async with self.lock(repo_id):
            try:
                repo = self.get(repo_id)
            except NotFound:
                return
            final = self.mirror(repo)
            parent = final.parent
            parent.mkdir(parents=True, exist_ok=True)
            parent.chmod(0o755)
            tmp = parent / f".{repo.name}.{secrets.token_hex(4)}.tmp"
            try:
                await git.run(["init", "--quiet", "--bare", "--shared=0644", str(tmp)])
                default = repo.default_branch or await self._remote_head(
                    *await asyncio.to_thread(self.remote, repo)
                )
                await self._fetch_into(repo, tmp)
                if final.exists():
                    shutil.rmtree(final)
                tmp.rename(final)
                fields: dict[str, Any] = {
                    "status": "ready",
                    "error": None,
                    "default_branch": default,
                    "last_fetch_at": now_iso(),
                }
                if protect_default and not repo.protected:
                    fields["protected"] = [default]
                repo = self._update(repo_id, **fields)
                await self._set_head(repo)
            except (GitError, OSError) as exc:
                shutil.rmtree(tmp, ignore_errors=True)
                why = self._failure(repo, "clone", exc)
                try:
                    self._update(repo_id, status="error", error=why)
                except NotFound:
                    pass
            except asyncio.CancelledError:
                shutil.rmtree(tmp, ignore_errors=True)
                raise

    def remote(self, repo: Repo) -> tuple[str, git.HttpsToken | git.SshKey | None]:
        """The repo's URL, as given, and what git logs in with. Over SSH: the repo's SSH key,
        else what plain ssh offers (the agent's keys in order); never a token. Over https: the
        repo's own dashboard token, else the one of the account it acts as (never another's),
        else this machine's credential helper (the host's default token serves the forge's API
        only, not git). Blocking: the account's token may have to be looked up."""
        if sshkeys.ssh_target(repo.url) is not None:
            if not repo.ssh_key:
                return repo.url, None
            state = self.services.config.state_dir
            return repo.url, git.SshKey(sshkeys.key_file(state, repo.ssh_key))
        if not (repo.forge_token or repo.forge_account) or not repo.url.startswith("https://"):
            return repo.url, None
        from agent_dashboard.repos.forges import forge_for, kind_of, tokens  # noqa: PLC0415

        host = (urlsplit(repo.url).hostname or "").lower()
        if repo.forge_token:
            token = tokens.stored(host, repo.forge_token)
        else:
            named = forge_for(host, repo.forge_account).account_token()
            if named is None:
                raise GitError(
                    f"this machine has no login for {repo.forge_account} on {host}: add its "
                    "token in the dashboard's settings (Forge accounts)"
                )
            token = named[0]
        if token is None:
            return repo.url, None
        user = "x-access-token" if kind_of(host) == "github" else "oauth2"
        return repo.url, git.HttpsToken(user, token)

    async def _remote_head(self, url: str, auth: git.HttpsToken | None = None) -> str:
        result = await git.run(
            ["ls-remote", "--symref", "--", url, "HEAD"],
            timeout=git.NETWORK_TIMEOUT_S,
            auth=auth,
        )
        for line in result.stdout.splitlines():
            if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
                name = line[len("ref: refs/heads/") : -len("\tHEAD")]
                try:
                    return await git.check_branch(name)
                except ValueError:
                    break
        return "main"

    async def _set_head(self, repo: Repo) -> None:
        if repo.default_branch:
            await git.run(
                ["symbolic-ref", "HEAD", f"refs/heads/{repo.default_branch}"],
                git_dir=self.mirror(repo),
            )

    async def refs(self, git_dir: Path, *patterns: str) -> dict[str, dict[str, str]]:
        result = await git.run(
            [
                "for-each-ref",
                "--format=%(refname)%00%(objectname)%00%(contents:subject)%00"
                "%(committerdate:iso-strict)",
                *patterns,
            ],
            git_dir=git_dir,
        )
        out = {}
        for line in result.stdout.splitlines():
            parts = line.split("\x00")
            if len(parts) == 4:
                out[parts[0]] = {"sha": parts[1], "subject": parts[2], "at": parts[3]}
        return out

    async def _fetch_into(self, repo: Repo, git_dir: Path) -> dict[str, tuple[str, str]]:
        """Fetch from the forge into ``refs/upstream``, then copy to the normal names.
        Returns the upstream branches that moved: name -> (old sha, new sha)."""
        url, auth = await asyncio.to_thread(self.remote, repo)
        await git.run(
            [
                "fetch",
                "--prune",
                "--no-tags",
                "--quiet",
                "--",
                url,
                "+refs/heads/*:refs/upstream/heads/*",
                "+refs/tags/*:refs/upstream/tags/*",
            ],
            git_dir=git_dir,
            timeout=git.NETWORK_TIMEOUT_S,
            auth=auth,
        )
        refs = await self.refs(git_dir, "refs/upstream/", "refs/heads/", "refs/tags/")
        wanted: dict[str, str] = {}
        for ref, info in refs.items():
            for kind in ("heads", "tags"):
                prefix = f"refs/upstream/{kind}/"
                if ref.startswith(prefix):
                    name = ref[len(prefix) :]
                    if kind == "heads" and name.startswith(AGENTS):
                        continue  # the agents/ namespace belongs to handed-in work
                    wanted[f"refs/{kind}/{name}"] = info["sha"]
        current = {
            ref: info["sha"]
            for ref, info in refs.items()
            if (ref.startswith("refs/heads/") and not ref.startswith("refs/heads/" + AGENTS))
            or ref.startswith("refs/tags/")
        }
        deletes = [ref for ref in current if ref not in wanted]
        updates = [(ref, sha) for ref, sha in wanted.items() if current.get(ref) != sha]
        if deletes:
            text = "".join(f"delete {ref}\n" for ref in deletes)
            await git.run(["update-ref", "--stdin"], git_dir=git_dir, stdin=text.encode())
        if updates:
            text = "".join(f"update {ref} {sha}\n" for ref, sha in updates)
            await git.run(["update-ref", "--stdin"], git_dir=git_dir, stdin=text.encode())
        moved = {}
        for ref, sha in updates:
            if ref.startswith("refs/heads/") and ref in current:
                moved[ref[len("refs/heads/") :]] = (current[ref], sha)
        return moved

    async def fetch(self, repo_id: str) -> tuple[Repo, dict[str, tuple[str, str]]]:
        """Fetch from the forge. A failure is recorded in ``error`` (and returned, not raised);
        a repo whose clone failed is cloned again."""
        repo = self.get(repo_id)
        if repo.status == "error" or not self.mirror(repo).is_dir():
            if repo.status != "cloning":
                self._update(repo_id, status="cloning", error=None)
                await self._clone(repo_id, protect_default=not repo.protected)
            return self.get(repo_id), {}
        if repo.status == "cloning":
            return repo, {}
        async with self.lock(repo_id):
            repo = self.get(repo_id)
            try:
                moved = await self._fetch_into(repo, self.mirror(repo))
            except (GitError, OSError) as exc:
                why = self._failure(repo, "fetch", exc)
                return self._update(repo_id, error=why), {}
            routes = repo.routes
            if routes:
                refs = await self.refs(self.mirror(repo), "refs/upstream/heads/")
                routes = [
                    r
                    for r in routes
                    if refs.get(f"refs/upstream/heads/{r.target}", {}).get("sha") == r.sha
                ]
            repo = self._update(repo_id, error=None, last_fetch_at=now_iso(), routes=routes)
        await self.shares.refresh(repo)
        return self.get(repo_id), moved

    async def branches(self, repo_id: str) -> Branches:
        repo = self.get(repo_id)
        path = self.mirror(repo)
        if not path.is_dir():
            return Branches(upstream=[], agents=[])
        slugs = {
            r["slug"]: r["agent"]
            for r in self.store.query("SELECT slug, agent FROM repo_agents WHERE repo=?", [repo_id])
        }
        upstream, agents = [], []
        for ref, info in (await self.refs(path, "refs/heads/")).items():
            name = branch_name(ref)
            branch = Branch(
                ref=ref,
                name=name,
                sha=info["sha"],
                subject=info["subject"],
                at=info["at"] or None,
            )
            if name.startswith(AGENTS):
                branch.agent = slugs.get(name.split("/")[1])
                agents.append(branch)
            else:
                upstream.append(branch)
        return Branches(upstream=upstream, agents=agents)

    # ------------------------------------------------------------------ publishing

    @staticmethod
    async def _log(git_dir: Path, *revs: str) -> list[PublishCommit]:
        args = ["log", "--format=%H%x1f%s", "-n", str(MAX_COMMITS), *revs, "--"]
        result = await git.run(args, git_dir=git_dir)
        commits = []
        for line in result.stdout.splitlines():
            sha_, _, subject = line.partition("\x1f")
            commits.append(PublishCommit(sha=sha_, subject=subject))
        return commits

    async def _commits(self, git_dir: Path, sha: str, target: str) -> list[PublishCommit]:
        base = f"refs/upstream/heads/{target}"
        has_base = (
            await git.run(["rev-parse", "--verify", "--quiet", base], git_dir, check=False)
        ).ok
        return await self._log(
            git_dir, sha, "--not", *([base] if has_base else ["--glob=refs/upstream/heads/*"])
        )

    async def _push_kind(
        self, git_dir: Path, sha: str, target: str, force: bool
    ) -> tuple[Literal["new", "fast_forward", "force", "diverged"], list[PublishCommit]]:
        """What pushing ``sha`` does to ``target`` as the last fetch saw it, and what it drops."""
        base = f"refs/upstream/heads/{target}"
        if not (await git.run(["rev-parse", "--verify", "--quiet", base], git_dir, check=False)).ok:
            return "new", []
        ancestor = await git.run(
            ["merge-base", "--is-ancestor", base, sha], git_dir=git_dir, check=False
        )
        if ancestor.ok:
            return "fast_forward", []
        if not force:
            return "diverged", []
        return "force", await self._log(git_dir, base, "--not", sha)

    @staticmethod
    def _destination_key(repo: Repo) -> str:
        # Keep local paths and credential selectors out of request output.
        return hashlib.sha256(
            repr(
                (
                    repo.url,
                    repo.role,
                    repo.forge_token,
                    repo.ssh_key,
                    repo.default_branch,
                    repo.protected,
                    *([repo.forge_account] if repo.forge_account else []),
                )
            ).encode()
        ).hexdigest()

    @staticmethod
    def _check_write(repo: Repo, target: str, delete: bool) -> None:
        local = repo.url.startswith(("/", "file://"))
        if not local and not repo.destination[0]:
            raise RepoConflict("cannot identify the destination on the forge")
        if delete:
            if RepoService._protected(repo, target):
                raise RepoConflict("cannot delete a default or protected branch")
            # Deletion always requires a separate, one-time decision, even on a fork.
            return
        if repo.role == "upstream" or (not local and repo.role == "unclassified"):
            raise RepoConflict("agent pushes require a user-marked fork or owned repository")

    @staticmethod
    def _protected(repo: Repo, target: str) -> bool:
        return target == repo.default_branch or any(
            fnmatch.fnmatchcase(target, pattern) for pattern in repo.protected
        )

    @staticmethod
    def _push_account(repo: Repo) -> str:
        """The login a push over https is made as, when the repo names an account or a token."""
        if not repo.url.startswith("https://"):
            return ""
        from agent_dashboard.repos.forges import tokens  # noqa: PLC0415

        if repo.forge_token and (store := tokens.store()) is not None:
            found = store.by_id(repo.forge_token)
            return found.login if found is not None else ""
        return repo.forge_account or ""

    async def _prepare(
        self,
        repo: Repo,
        branch: str,
        target: str | None,
        force: bool,
        requested_by: str | None,
        delete: bool = False,
    ) -> PublishRequest:
        path = self._ready(repo)
        try:
            name = await git.check_branch(branch_name(branch.strip()))
            target = await git.check_branch((target or default_target(name)).strip(), "target")
        except ValueError as exc:
            raise GraphError(str(exc)) from None
        if target.startswith(AGENTS):
            raise GraphError("the target cannot be an agents/ branch")
        if requested_by:
            self._check_write(repo, target, delete)
        result = await git.run(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{name}^{{commit}}"],
            git_dir=path,
            check=False,
        )
        if not result.ok:
            raise GraphError(f"repo {repo.name} has no branch {name}")
        sha = result.stdout.strip()
        push, overwrites = await self._push_kind(path, sha, target, force)
        seen = await git.run(
            ["rev-parse", "--verify", "--quiet", f"refs/upstream/heads/{target}"],
            git_dir=path,
            check=False,
        )
        expected = seen.stdout.strip() if seen.ok else ""
        if delete and (not expected or expected != sha):
            raise RepoConflict("fetch the forge branch before asking to delete it")
        host, project = repo.destination
        return PublishRequest(
            expected_sha=expected,
            delete=delete,
            role=repo.role,
            forge_host=host,
            destination_key=self._destination_key(repo),
            id=new_id(),
            repo_id=repo.id,
            requested_by=requested_by,
            source=f"refs/heads/{name}",
            target=target,
            force=force,
            commits=await self._commits(path, sha, target),
            created_at=now_iso(),
            sha=sha,
            push=push,
            overwrites=overwrites,
            forge_project=project,
            account=self._push_account(repo),
        )

    async def publish_as_user(
        self, repo_id: str, branch: str, target: str | None, force: bool
    ) -> PublishRequest:
        """A publish the user starts needs no approval: it runs now."""
        repo = self.get(repo_id)
        async with self.lock(repo.id):
            req = await self._prepare(self.get(repo_id), branch, target, force, None)
        self._save_request(req, repo.project_id, insert=True)
        return await self._execute(repo, req)

    async def _execute(
        self, repo: Repo, req: PublishRequest, *, automatic: bool = False
    ) -> PublishRequest:
        async with self.lock(repo.id):
            repo = self.get(repo.id)
            if self.request(req.id).status != "pending":
                raise RepoConflict("request already decided")
            if req.destination_key != self._destination_key(repo) or req.expected_sha is None:
                raise RepoConflict("destination or policy changed or unknown; reject and ask again")
            if req.requested_by:
                self._check_write(repo, req.target, req.delete)
                agent = self.services.graph.get_agent(req.requested_by)
                if (
                    agent.project != repo.project_id
                    or "repos.publish" not in effective_capabilities(agent)
                ):
                    raise RepoConflict("the requester no longer has publish permission")
            if req.scope == "route" and not self._route_allowed(repo, req):
                raise RepoConflict("only ordinary pushes to unprotected branches can use a route")
            if automatic and not self._matches_route(repo, req):
                raise RepoConflict("route approval expired")
            path = self._ready(repo)
            args = ["push", "--porcelain", "--no-verify"]
            # Even a plain update must fail if the branch was deleted after the fetch.
            # Only use a lease after checking ancestry: a lease alone permits rewinds.
            args.append(f"--force-with-lease=refs/heads/{req.target}:{req.expected_sha}")
            try:
                if req.push == "diverged":
                    raise GitError("not a fast-forward: fetch, rebase and submit again")
                url, auth = await asyncio.to_thread(self.remote, repo)
                source = "" if req.delete else req.sha
                result = await git.run(
                    [*args, "--", url, f"{source}:refs/heads/{req.target}"],
                    git_dir=path,
                    timeout=git.NETWORK_TIMEOUT_S,
                    check=False,
                    auth=auth,
                )
            except (GitError, OSError) as exc:
                result = None
                error = str(exc)
            output = ""
            if result is not None:
                output = "\n".join(
                    line[len("remote:") :].strip()
                    for line in result.stderr.splitlines()
                    if line.startswith("remote:") and line[len("remote:") :].strip()
                )
                error = None if result.ok else self._push_error(req, result)
            req = req.model_copy(
                update={
                    "status": "published" if error is None else "failed",
                    "error": error,
                    "output": output,
                    "decided_at": req.decided_at or now_iso(),
                }
            )
            if error is None:
                text = (
                    f"update refs/upstream/heads/{req.target} {req.sha}\n"
                    f"update refs/heads/{req.target} {req.sha}\n"
                )
                if req.delete:
                    text = (
                        f"delete refs/upstream/heads/{req.target}\ndelete refs/heads/{req.target}\n"
                    )
                routes = [r for r in repo.routes if r.target != req.target]
                if req.scope == "route":
                    routes.append(
                        PublishRoute(
                            agent=req.requested_by,
                            source=req.source,
                            target=req.target,
                            sha=req.sha,
                        )
                    )
                if routes != repo.routes:
                    self._update(repo.id, routes=routes)
                try:
                    await git.run(["update-ref", "--stdin"], git_dir=path, stdin=text.encode())
                except GitError as exc:
                    log.warning("recording the push of %s failed: %s", repo.name, exc)
            self._save_request(req, repo.project_id)
        if req.status == "published":
            await self.shares.refresh(repo)
        return req

    @staticmethod
    def _push_error(req: PublishRequest, result: git.GitResult) -> str:
        text = result.stdout + "\n" + result.stderr
        if "stale info" in text:
            return (
                f"{req.target} on the forge moved since the last fetch, so the push was "
                "refused: fetch, look at what changed, rebase and ask again"
            )
        if "non-fast-forward" in text or "fetch first" in text:
            return (
                f"not a fast-forward: {req.target} on the forge has commits that {req.source} "
                f"does not have. Fetch (anet repo fetch), rebase the branch onto {req.target}, "
                "submit it again and publish again"
            )
        return git.explain(result.stderr) or f"git push failed ({result.code})"

    @staticmethod
    def _route_allowed(repo: Repo, req: PublishRequest) -> bool:
        return bool(
            req.requested_by
            and not req.force
            and not req.delete
            and req.push in ("new", "fast_forward")
            and not RepoService._protected(repo, req.target)
        )

    @classmethod
    def _matches_route(cls, repo: Repo, req: PublishRequest) -> bool:
        return (
            cls._route_allowed(repo, req)
            and req.push == "fast_forward"
            and any(
                (r.agent, r.source, r.target, r.sha)
                == (req.requested_by, req.source, req.target, req.expected_sha)
                for r in repo.routes
            )
        )

    async def approve(self, request_id: str, scope: ApprovalScope = "once") -> PublishRequest:
        req = self.request(request_id)
        if req.status != "pending":
            raise RepoConflict(f"the request is already {req.status}")
        try:
            repo = self.get(req.repo_id)
        except NotFound:
            raise RepoConflict("the repo of this request was removed") from None
        req.scope = scope
        req.decided_at = now_iso()
        req = await self._execute(repo, req)
        self._resolve_attention(req)
        if req.status == "published":
            action = "deleted" if req.delete else f"published {req.source} to"
            note = (
                f"{action} {req.forge_project or repo.name}:{req.target} "
                f"(approved by the user, scope: {req.scope}; no other actions approved)"
            )
            if req.output:
                note += "\nThe forge said:\n" + req.output
        else:
            action = "deleting" if req.delete else f"publishing {req.source} to"
            note = f"{action} {req.forge_project or repo.name}:{req.target} failed: {req.error}"
        self._tell_requester(req, repo, note)
        if req.status == "failed":
            what = "Deleting" if req.delete else f"Pushing {branch_name(req.source)} to"
            where = "/".join(filter(None, (req.forge_host, req.forge_project))) or repo.name
            self.show_failure(req.requested_by, f"{what} {where}:{req.target}", req.error)
        return req

    async def reject(self, request_id: str) -> PublishRequest:
        async with self.lock(self.request(request_id).repo_id):
            return self._reject(request_id)

    def _reject(self, request_id: str) -> PublishRequest:
        req = self.request(request_id)
        if req.status != "pending":
            raise RepoConflict(f"the request is already {req.status}")
        req = req.model_copy(update={"status": "rejected", "decided_at": now_iso()})
        project = self._project_of_request(req)
        self._save_request(req, project)
        self._resolve_attention(req)
        try:
            repo = self.get(req.repo_id)
            action = "deleting" if req.delete else f"publishing {req.source} to"
            self._tell_requester(
                req,
                repo,
                f"the user rejected {action} {req.forge_project or repo.name}:{req.target}",
            )
        except NotFound:
            pass
        return req

    def _project_of_request(self, req: PublishRequest) -> str:
        row = self.store.query_one("SELECT project FROM repo_requests WHERE id=?", [req.id])
        return row["project"] if row else ""

    # ------------------------------------------------------------------ notes and attention

    def _attention(self) -> Any | None:
        try:
            return self.services.get("attention")
        except LookupError:
            return None

    def _resolve_attention(self, req: Any) -> None:
        attention = self._attention()
        if attention is not None and req.attention:
            try:
                attention.resolve(req.attention)
            except NotFound:
                pass

    def show_failure(self, agent_id: str | None, what: str, error: str | None) -> None:
        """What the user approved did not happen: say so, and why, in Attention. The item they
        approved is closed, and without this only the agent would know."""
        attention = self._attention()
        if attention is None or not agent_id:
            return
        try:
            attention.raise_item(
                agent_id,
                "error",
                f"{what} failed after your approval: {error or 'no reason given'}",
            )
        except NotFound:
            pass  # the agent is gone; the request keeps its error in the Repos view

    def _role_items(self, repo: Repo, resolve: bool = False) -> list[Any]:
        """The open attention items that ask whose repository ``repo`` is."""
        attention = self._attention()
        if attention is None:
            return []
        items = [
            i
            for i in attention.list(project=repo.project_id)
            if i.kind == "role" and i.summary.endswith(f"[repo {repo.id}]")
        ]
        if resolve:
            for item in items:
                attention.resolve(item.id)
        return items

    def _ask_role(self, agent: AgentNode, repo: Repo) -> str:
        """Ask the user whose repository ``repo`` is, which only they may say; returns what to
        tell the agent that wants to push to it."""
        off = f"the user has not said yet whose repository {repo.name} is, so agents cannot push"
        by_hand = "the user sets it in the Repos view (Whose repository)"
        attention = self._attention()
        if attention is None:
            return f"{off}; {by_hand}"
        summary = (
            f"{agent.name} wants to push to {repo.name} ({'/'.join(repo.destination)}). Whose "
            f"repository is it? Agents push only to your own repositories and forks. "
            f"[repo {repo.id}]"
        )
        asked = [
            i
            for i in attention.list(open_only=False, agent=agent.id)
            if i.kind == "role" and i.summary == summary
        ]
        if asked and all(i.resolved_at is not None for i in asked):
            return f"{off}. They were asked before and left it open: {by_hand}"
        attention.raise_item(agent.id, "role", summary)
        return (
            f"{off}. They now see this question with buttons in Attention, and you get a message "
            "when they answer. Do not raise a blocker for it and do not retry before that; go on "
            "with other work"
        )

    def _role_decided(self, repo: Repo) -> None:
        """The user said whose repository it is: answer the agents that waited for it."""
        if repo.role == "unclassified":
            return
        text = (
            f"the user marked {repo.name} as upstream: agents never push there"
            if repo.role == "upstream"
            else f"the user marked {repo.name} as {repo.role}: go on with the push you wanted"
        )
        for item in self._role_items(repo, resolve=True):
            self.tell(item.agent, repo.project_id, text)

    def tell(self, agent_id: str, project: str, text: str) -> None:
        """A note from the dashboard to an agent, as a direct message from the user's side."""
        try:
            self.services.get("messaging").send(
                "user", agent_id, f"[repos] {text}", project=project
            )
        except Exception as exc:  # noqa: BLE001 - a note must never fail the operation
            log.info("repos note to %s not delivered: %s", agent_id, exc)

    def _tell_requester(self, req: PublishRequest | ChangeRequest, repo: Repo, text: str) -> None:
        if req.requested_by:
            self.tell(req.requested_by, repo.project_id, text)

    # ------------------------------------------------------------------ the agents' side

    @staticmethod
    def visible(state: GraphState, agent: AgentNode, repo: Repo) -> bool:
        """Repos of the agent's own level and every level above it."""
        if repo.project_id != agent.project:
            return False
        if repo.level is None or repo.level in state.ancestors(agent.id):
            return True
        return any(s.form == "mirror" and RepoShares.applies(state, agent, s) for s in repo.shares)

    @staticmethod
    def manages(state: GraphState, agent: AgentNode, repo: Repo) -> bool:
        """``repos.manage`` covers repos at the caller's level and below (False for an agent
        that does not hold it)."""
        from agent_dashboard.capabilities.registry import effective_capabilities  # noqa: PLC0415

        if repo.project_id != agent.project or "repos.manage" not in effective_capabilities(agent):
            return False
        if agent.parent is None:
            return True
        if repo.level is None:
            return False
        return repo.level == agent.parent or repo.level in state.descendants(agent.parent)

    @staticmethod
    def reaches(agent: AgentNode, repo: Repo) -> bool:
        """``repos.manage`` reaches the forge side of every repo of the caller's project
        (fetch, CI, pull requests; publishing with its own option), wherever the caller sits:
        a task's lead sits in the task's group, below the project's repos."""
        from agent_dashboard.capabilities.registry import effective_capabilities  # noqa: PLC0415

        return repo.project_id == agent.project and "repos.manage" in effective_capabilities(agent)

    @staticmethod
    def forge_only(repo: Repo) -> str:
        """The refusal for a holder of ``repos.manage`` that reaches the repo's forge only."""
        return (
            f"repo {repo.name} is not at your level or below: you can still read its CI and "
            "pull requests, fetch it and publish to its forge; dropping and sharing need an "
            "agent of that level"
        )

    def find(self, agent: AgentNode, name: str, side: RepoSide = "see") -> Repo:
        state = self.services.graph.load()
        for repo in self.list(agent.project):
            if repo.name != name and repo.id != name:
                continue
            if side == "forge" and self.reaches(agent, repo):
                return repo
            if side == "local" and self.manages(state, agent, repo):
                return repo
            if side == "see" and (
                self.visible(state, agent, repo) or self.manages(state, agent, repo)
            ):
                return repo
            if side == "local" and self.reaches(agent, repo):
                raise PermissionError(self.forge_only(repo))
        raise NotFound(f"no repo {name!r} you can see; `anet repo list` shows yours")

    def slug(self, repo_id: str, agent: AgentNode) -> str:
        row = self.store.query_one(
            "SELECT slug FROM repo_agents WHERE repo=? AND agent=?", [repo_id, agent.id]
        )
        if row is not None:
            return row["slug"]
        base = slugify(agent.name)
        taken = {
            r["slug"]
            for r in self.store.query("SELECT slug FROM repo_agents WHERE repo=?", [repo_id])
        }
        slug = base if base not in taken else f"{base}-{agent.id[:8]}"
        while slug in taken:
            slug = f"{base}-{secrets.token_hex(3)}"
        self.store.execute(
            "INSERT INTO repo_agents(repo, agent, slug) VALUES(?,?,?)", [repo_id, agent.id, slug]
        )
        return slug

    async def submit(
        self,
        agent: AgentNode,
        repo_name: str,
        branch: str,
        sha: str,
        staged: str | None,
        bundle: str | None,
    ) -> dict[str, Any]:
        repo = self.find(agent, repo_name)
        path = self._ready(repo)
        branch = await git.check_branch(branch)
        if not git.SHA_RE.match(sha):
            raise ValueError("sha must be a full commit id")
        slug = self.slug(repo.id, agent)
        dest = f"refs/heads/{AGENTS}{slug}/{branch}"
        owner = self.store.query_one(
            "SELECT agent FROM repo_agents WHERE repo=? AND slug=?", [repo.id, slug]
        )
        if owner is None or owner["agent"] != agent.id:  # never another agent's ref
            raise PermissionError(f"{dest} belongs to another agent")
        data = self._take_bundle(agent, staged, bundle) if bundle else None
        async with self.lock(repo.id):
            if data is None:
                found = await git.run(
                    ["cat-file", "-e", f"{sha}^{{commit}}"], git_dir=path, check=False
                )
                if not found.ok:
                    raise ValueError(
                        f"the mirror does not have {sha[:12]} and no bundle came with it"
                    )
                await git.run(["update-ref", dest, sha], git_dir=path)
            else:
                await self._fetch_bundle(path, data, branch, sha, dest)
        self.changed(repo.project_id)
        await self.shares.refresh(repo)
        self._tell_managers(agent, repo, dest, sha)
        return {"repo": repo.name, "ref": dest, "branch": dest[len("refs/heads/") :], "sha": sha}

    def _take_bundle(self, agent: AgentNode, staged: str | None, bundle: str) -> bytes:
        """Read the staged bundle from the agent's outbox without following any link, then
        remove the staged folder."""
        if not staged or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", staged) or bundle != BUNDLE_NAME:
            raise ValueError("invalid staged bundle")
        runtime = self.services.runtimes.get(agent.runtime)
        box = Path(runtime.mailbox_dir(agent))
        parts = [box.name, "outbox", "files", staged]
        try:
            data = safefs.read_file(box.parent, [*parts, bundle], MAX_BUNDLE_BYTES)
        except safefs.UnsafePath as exc:
            raise ValueError(f"bundle refused: {exc}") from None
        except OSError as exc:
            raise ValueError(
                f"bundle refused: {exc.strerror or exc} (limit {MAX_BUNDLE_BYTES // 1000000} MB)"
            ) from None
        finally:
            try:
                safefs.remove(box.parent, parts)
            except OSError:
                pass
        if data is None:
            raise ValueError("the bundle was not found in your outbox")
        return data

    async def _fetch_bundle(
        self, path: Path, data: bytes, branch: str, sha: str, dest: str
    ) -> None:
        tmp_dir = self.services.config.state_dir / "repos-tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"{secrets.token_hex(8)}.bundle"
        tmp.write_bytes(data)
        try:
            heads = await git.run(["bundle", "list-heads", str(tmp)], git_dir=path, check=False)
            if not heads.ok:
                raise ValueError("not a valid git bundle")
            listed = dict(
                (ref, s) for s, _, ref in (ln.partition(" ") for ln in heads.stdout.splitlines())
            )
            if listed.get(f"refs/heads/{branch}") != sha:
                raise ValueError(f"the bundle does not carry refs/heads/{branch} at {sha[:12]}")
            result = await git.run(
                ["fetch", "--quiet", "--no-tags", "--", str(tmp), f"+refs/heads/{branch}:{dest}"],
                git_dir=path,
                check=False,
            )
            if not result.ok:
                if "prerequisite" in result.stderr or "missing" in result.stderr:
                    raise ValueError(
                        "the mirror lacks commits the bundle builds on: fetch your clone from "
                        "the mirror (git fetch origin), rebase, and submit again"
                    )
                raise ValueError(f"the bundle was refused: {git.explain(result.stderr)}")
        finally:
            tmp.unlink(missing_ok=True)

    def _tell_managers(self, agent: AgentNode, repo: Repo, ref: str, sha: str) -> None:
        state = self.services.graph.load()
        for node in state.nodes.values():
            if (
                isinstance(node, AgentNode)
                and node.id != agent.id
                and self.manages(state, node, repo)
            ):
                self.tell(
                    node.id,
                    repo.project_id,
                    f"{agent.name} submitted {branch_name(ref)} ({sha[:12]}) to repo {repo.name}",
                )

    async def request_publish(
        self,
        agent: AgentNode,
        repo: Repo,
        branch: str,
        target: str | None,
        force: bool,
        reason: str,
        *,
        expected_project: str | None = None,
        delete: bool = False,
    ) -> PublishRequest:
        if delete and (not reason.strip() or target != branch or force):
            raise RepoConflict("deletion requires one branch and a reason")
        async with self.lock(repo.id):
            repo = self.get(repo.id)
            if expected_project is not None and (
                not expected_project or repo.push_project != expected_project
            ):
                raise RepoConflict(
                    f"expected {expected_project!r}, {repo.name} pushes to {repo.push_project!r}"
                )
            if not delete and repo.role == "unclassified" and repo.destination[0]:
                raise RepoConflict(self._ask_role(agent, repo))
            req = await self._prepare(repo, branch, target, force, agent.id, delete)
        req.reason = reason
        if self._matches_route(repo, req):
            req.scope = "route"
            self._save_request(req, repo.project_id, insert=True)
            return await self._execute(repo, req, automatic=True)
        protected = self._protected(repo, req.target)
        summary = publish_summary(agent.name, repo.name, req, protected)
        attention = self._attention()
        if attention is not None:
            req.attention = attention.raise_item(agent.id, "publish", summary).id
        self._save_request(req, repo.project_id, insert=True)
        return req

    async def drop(self, agent: AgentNode, repo: Repo, branch: str) -> str:
        path = self._ready(repo)
        name = branch_name(branch.strip())
        if not name.startswith(AGENTS):
            raise ValueError("only agents/<slug>/<branch> refs can be dropped")
        await git.check_branch(name)
        ref = f"refs/heads/{name}"
        async with self.lock(repo.id):
            result = await git.run(["update-ref", "-d", ref], git_dir=path, check=False)
            if not result.ok:
                raise ValueError(f"cannot drop {name}: {git.explain(result.stderr)}")
        self.changed(repo.project_id)
        return ref

    def clone_path(self, agent: AgentNode, repo: Repo) -> str:
        try:
            shared = self.services.runtimes.get(agent.runtime).agent_paths(agent).shared
        except Exception:  # noqa: BLE001
            shared = str(self.mirror(repo).parent.parent)
        return f"{str(shared).rstrip('/')}/repos/{repo.storage_name}.git"

    # ------------------------------------------------------------------ shares

    @staticmethod
    def level_node(level: ShareLevel) -> str | None:
        """The group (or agent) a share level stands for; None for the project's top level."""
        return None if level.kind == "project" else level.id

    def hand_over_refusal(
        self, state: GraphState, agent: AgentNode, repo: Repo, level: ShareLevel
    ) -> str | None:
        """Why ``agent`` may not share ``repo`` at ``level`` (None: it may).

        The caller has already checked that ``level`` is the agent's own level or a node in its
        scope (its level and below). On top of that, either the agent manages the repo
        (``repos.manage``) and ``level`` lies at or below the repo's home, or the agent is a
        manager and sees the repo itself: it hands a repo of its level down to its agents.
        """
        if repo.project_id != agent.project:
            return f"repo {repo.name} belongs to another project"
        if self.manages(state, agent, repo):
            node = self.level_node(level)
            if repo.level is None or node == repo.level:
                return None
            if node is not None and repo.level in state.ancestors(node):
                return None
            return (
                f"repo {repo.name} has its home at another level; you share it only at its "
                "home level and below. Ask the user to share it from the dashboard."
            )
        if agent.options.manager and self.visible(state, agent, repo):
            return None
        if self.reaches(agent, repo):
            return self.forge_only(repo)
        return (
            f"you may not hand repo {repo.name} over: a manager hands over the repos it sees, "
            "repos.manage covers the repos of your level and below"
        )

    async def share_as_agent(
        self,
        agent: AgentNode,
        repo: Repo,
        form: str,
        ref: str | None,
        name: str | None,
        level: ShareLevel | None = None,
    ) -> RepoShare:
        """An agent shares at its own level or below it (``level``), see hand_over_refusal."""
        level = level or RepoShares.own_level(agent)
        refusal = self.hand_over_refusal(self.services.graph.load(), agent, repo, level)
        if refusal:
            raise PermissionError(refusal)
        return await self.shares.share(repo, level, form, ref, name, agent.id)  # type: ignore[arg-type]

    def own_shares(
        self,
        agent: AgentNode,
        repo: Repo,
        name: str | None,
        level: ShareLevel | None = None,
    ) -> list[RepoShare]:
        level = level or RepoShares.own_level(agent)
        return [s for s in repo.shares if s.level == level and (name is None or s.name == name)]

    async def share_from_bundle(self, entry: Any, level: str, target: str) -> Any:
        """A bundle entry naming a repo, placed at a sharing level: the repo share there
        (an existing one of the same name is kept). Returns the sharing entry."""
        kind = {v: k for k, v in SHARING_LEVEL.items()}.get(level)
        if kind is None:
            raise GraphError("repos are shared inside one project, not at the shared level")
        sharing = self.services.get("sharing")
        _, project = sharing.resolve_target(level, target)
        repo = next((r for r in self.list(project) if r.name == entry.repo), None)
        if repo is None:
            raise NotFound("no repo of that name in this project; skipped")
        form = entry.as_ or "checkout"
        name = entry.name or (f"{repo.name}.git" if form == "mirror" else repo.name)
        for share in sharing.list(project):
            if (share.level, share.target, share.name) == (level, target, name):
                if share.source_kind == "repo":
                    return share
                raise GraphError(f"'{name}' is already shared at this level")
        record = await self.shares.share(
            repo, ShareLevel(kind=kind, id=target), form, entry.ref, name, None
        )
        return sharing.get(record.id)
