"""The forge interface and what every forge shares: HTTP without redirects (a token never goes
to another place), log files, the report entries.

A *change* is a merge request (GitLab) or pull request (GitHub); a *run* is a pipeline or a
workflow run. Every forge answers the same questions:

``change(project, number)``      the context of a change and its current runs
``branch(project, branch)``      the context of a branch and its current runs
``open_changes(project, source)``  numbers of the open changes (``source``: the repo's own
                                   project, so a forge may keep only the changes from a fork)
``collect(project, run, out, entry)``  failed jobs of a run (and of runs it triggered), logs
                                   written to ``out``

Writing (``repos/changes.py``, only after the user approved) has its own methods below; each
returns the link to what it made.

Only current runs count: the newest run per workflow or pipeline for the tested commit, never an
older failure.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from agent_dashboard.repos.forges.tokens import store
from agent_dashboard.repos.models import ChangeState

MAX_JOBS = 30  # failed jobs listed and downloaded per change or branch
MAX_LOG_BYTES = 8 * 1024 * 1024  # the tail of a longer log is kept
TIMEOUT_S = 30


class CiError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        # The HTTP status the forge answered with, when it refused.
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None  # never follow with the token: callers decide


class Http:
    """JSON and raw GETs below ``base`` with fixed headers; redirects are not followed."""

    def __init__(self, label: str, base: str, headers: dict[str, str], hint: str) -> None:
        self.label, self.base, self.headers, self.hint = label, base, headers, hint
        self.opener = build_opener(_NoRedirect)

    def request(self, path: str, params: dict[str, Any] | None = None):
        url = path if path.startswith("https://") else self.base + path
        if params:
            url += "?" + urlencode(params)
        return self.opener.open(Request(url, headers=self.headers), timeout=TIMEOUT_S)

    def get(self, path: str, params: dict[str, Any] | None = None, raw: bool = False):
        """``(data, headers)``; raises ``CiError``."""
        try:
            with self.request(path, params) as response:
                data = response.read(MAX_LOG_BYTES * 4 if raw else None)
                return (data if raw else json.loads(data)), response.headers
        except HTTPError as exc:
            hint = f" ({self.hint})" if exc.code in (401, 403, 404) else ""
            raise CiError(f"{self.label} HTTP {exc.code} for {path}{hint}", exc.code) from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise CiError(f"{self.label} request for {path} failed: {exc}") from None

    def send(self, method: str, path: str, body: dict[str, Any]) -> Any:
        """A write; returns the parsed answer (None when empty). Never repeated: a request
        without an answer may have arrived."""
        url = path if path.startswith("https://") else self.base + path
        headers = {**self.headers, "Content-Type": "application/json"}
        request = Request(url, data=json.dumps(body).encode(), headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=TIMEOUT_S) as response:
                data = response.read()
        except HTTPError as exc:
            raise CiError(
                f"{self.label} refused (HTTP {exc.code}): {_reason(exc)}", exc.code
            ) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise CiError(
                f"no answer from {self.label} ({exc}); it may have arrived, look there first"
            ) from None
        try:
            return json.loads(data) if data.strip() else None
        except ValueError:
            raise CiError(f"{self.label} sent an unreadable answer; look there first") from None


def _reason(exc: HTTPError) -> str:
    """What the forge says about a refused write, in one short line."""
    try:
        answer = json.loads(exc.read(64 * 1024))
    except (ValueError, OSError):
        return "no reason given"
    if not isinstance(answer, dict):
        return str(answer)[:500]
    parts = [answer.get("message") or answer.get("error") or ""]
    for error in answer.get("errors") or []:
        parts.append(error.get("message") or "" if isinstance(error, dict) else error)
    text = "; ".join(p if isinstance(p, str) else json.dumps(p) for p in parts if p)
    return text[:500] or "no reason given"


def write_log(out: Path, job_id: Any, name: str, data: bytes, record: dict[str, Any]) -> None:
    """Keep the tail of ``data`` as ``<id>-<name>.log`` and note it in ``record``."""
    if len(data) > MAX_LOG_BYTES:
        data = data[-MAX_LOG_BYTES:]
        record["log_truncated"] = True
    log_name = f"{job_id}-{re.sub(r'[^A-Za-z0-9_.-]', '_', name)[:100]}.log"
    (out / log_name).write_bytes(data)
    (out / log_name).chmod(0o644)
    record["log"] = log_name


def new_entry(context: dict[str, Any], runs: list[dict[str, Any]], errors: list[str]) -> dict:
    return {
        "context": context,
        "runs": runs,
        "checked_runs": [],
        "jobs": [],
        "triggers": [],
        "errors": errors,  # shared with the whole report
    }


def job_record(job_id: Any, name: str, run: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {"id": job_id, "name": name, "run_id": run.get("id"), "sha": run.get("sha"),
            "log": None, **fields}  # fmt: skip


# ``token_id`` for a forge that skips the dashboard's tokens (to tell what would be used
# without them).
FALLBACK_ONLY = "-"


class MachineAccounts(NamedTuple):
    """Accounts this machine is logged in to on a host, outside the dashboard's tokens."""

    logins: list[str]
    # The one used when nothing is chosen; None: not known without asking the forge.
    active: str | None


class Forge(ABC):
    kind: str
    # How the forge numbers its changes in text: "!" (GitLab) or "#" (GitHub).
    change_mark: str

    def __init__(self, host: str, account: str | None = None, token_id: str | None = None) -> None:
        self.host = host
        # The login to act as: its token is used; null: the one the token belongs to.
        self.account = account
        # The dashboard token to use (``Repo.forge_token``); null: the host's default.
        self.token_id = token_id

    def token(self) -> str:
        return self.token_and_source()[0]

    def token_and_source(self) -> tuple[str, str]:
        """The token and where it came from: the repo's own dashboard token, else the one of the
        account to act as, else the host's default (a token or an account of this machine), else
        the forge's own places (``fallback_token``). Writes check whose it is
        (``account_in_use``)."""
        found = None if self.token_id == FALLBACK_ONLY else store()
        if self.token_id and found is not None:
            own = found.by_id(self.token_id)
            if own is not None and own.host == self.host.lower():
                return own.token, f"dashboard token {own.label}"
        if self.token_id != FALLBACK_ONLY and (named := self.account_token()) is not None:
            return named
        if found is not None and (default := found.default(self.host)) is not None:
            return default.token, f"dashboard token {default.label} (host default)"
        if found is not None and (login := found.default_account(self.host)) is not None:
            # Never another account in its place: the user chose this one.
            if (machine := self.machine_token(login)) is None:
                raise CiError(
                    f"this machine is no longer logged in to {self.host} as {login}, its default "
                    "account: the user logs in again or chooses another default in the "
                    "dashboard's settings (Forge accounts)"
                )
            return machine[0], f"{machine[1]} (host default)"
        return self.fallback_token()

    def account_token(self) -> tuple[str, str] | None:
        """Token and source of the account to act as; None: this machine has no login for it.
        A stored token whose account is not known yet is looked up once."""
        if not self.account:
            return None
        found = store()
        for token in found.all() if found is not None else []:
            if token.host != self.host.lower():
                continue
            login = token.login
            if not login:
                try:
                    login = type(self)(self.host, token_id=token.id).login()
                except CiError:
                    continue
                found.remember_login(token, login)
            if login.lower() == self.account.lower():
                return token.token, f"dashboard token {token.label}"
        return self.machine_token(self.account)

    def machine_token(self, login: str) -> tuple[str, str] | None:
        """Token and source of an account this machine is logged in to, when the forge's own
        places can hold several; None: not logged in."""
        return None

    def machine_accounts(self) -> MachineAccounts:
        """The accounts ``machine_token`` knows; asks this machine, never the forge."""
        return MachineAccounts([], None)

    @abstractmethod
    def fallback_token(self) -> tuple[str, str]:
        """``(token, source)`` from the environment or the forge's CLI; raises ``CiError``."""

    @abstractmethod
    def change(self, project: str, number: int) -> tuple[dict, list[dict]]: ...

    @abstractmethod
    def branch(self, project: str, branch: str) -> tuple[dict, list[dict]]: ...

    @abstractmethod
    def open_changes(self, project: str, source: str) -> list[int]: ...

    @abstractmethod
    def collect(self, project: str, run: dict, out: Path, entry: dict, seen: set) -> None: ...

    # ------------------------------------------------------------------ writing

    @abstractmethod
    def login(self) -> str:
        """Login the token belongs to."""

    def account_in_use(self, own: str) -> str:
        """The login writes are made as; refuses when the user set another one.

        A token that may not read its own user (a fine-grained GitLab token without User: Read)
        acts as the repo's account, else as the owner of ``own``, the repo's own project; the
        forge still refuses a write the token may not make."""
        try:
            login = self.login()
        except CiError as exc:
            if exc.status != 403:
                raise
            return self.account or own.split("/", 1)[0]
        if self.account and login.lower() != self.account.lower():
            raise CiError(
                f"this machine has no login for {self.account} on {self.host}, only one that "
                f"belongs to {login}: the user adds it in the dashboard's settings (Forge accounts)"
            )
        return login

    @abstractmethod
    def branch_sha(self, project: str, branch: str) -> str: ...

    def fork_of(self, project: str) -> str:
        """The project ``project`` was forked from, "" when none (or it cannot be read)."""
        return ""

    @abstractmethod
    def read_change(self, project: str, number: int) -> ChangeState: ...

    @abstractmethod
    def open_change(
        self, project: str, own: str, source: str, target: str, title: str, body: str, draft: bool
    ) -> tuple[int, str]: ...

    @abstractmethod
    def edit_change(
        self, project: str, number: int, title: str | None, body: str | None, target: str | None
    ) -> str: ...

    @abstractmethod
    def close_change(self, project: str, number: int) -> str:
        """Close it without merging; the web URL."""

    @abstractmethod
    def comment(self, project: str, number: int, body: str) -> str: ...

    @abstractmethod
    def approve(self, project: str, number: int, sha: str, body: str) -> str: ...

    @abstractmethod
    def automerge(self, project: str, number: int, sha: str, method: str) -> str: ...

    @abstractmethod
    def merge(self, project: str, number: int, sha: str, method: str) -> str: ...

    # ------------------------------------------------------------------ repositories

    @abstractmethod
    def read_repo(self, path: str) -> dict[str, Any] | None:
        """``{"path", "archived", "private", "url"}`` of ``owner/name``; None when it does not
        exist (or the token may not see it)."""

    @abstractmethod
    def create_repo(self, path: str, private: bool, description: str, login: str) -> str:
        """Create ``owner/name`` (owner: the login, else an organization or group); its URL."""

    @abstractmethod
    def archive_repo(self, path: str, archived: bool) -> str: ...

    @abstractmethod
    def delete_repo(self, path: str) -> None: ...

    def change_context(self, number: int, **fields: Any) -> dict[str, Any]:
        return {"type": "change", "number": number, "label": f"{self.change_mark}{number}",
                **fields}  # fmt: skip

    @staticmethod
    def branch_context(branch: str, **fields: Any) -> dict[str, Any]:
        return {"type": "branch", "number": None, "label": branch, "branch": branch, **fields}

    @staticmethod
    def full(entry: dict[str, Any]) -> bool:
        if len(entry["jobs"]) >= MAX_JOBS:
            entry["truncated"] = True
            return True
        return False
