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

Only current runs count: the newest run per workflow or pipeline for the tested commit, never an
older failure.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_JOBS = 30  # failed jobs listed and downloaded per change or branch
MAX_LOG_BYTES = 8 * 1024 * 1024  # the tail of a longer log is kept
TIMEOUT_S = 30


class CiError(Exception):
    pass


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
            raise CiError(f"{self.label} HTTP {exc.code} for {path}{hint}") from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise CiError(f"{self.label} request for {path} failed: {exc}") from None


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


class Forge(ABC):
    kind: str
    # How the forge numbers its changes in text: "!" (GitLab) or "#" (GitHub).
    change_mark: str

    def __init__(self, host: str) -> None:
        self.host = host

    @abstractmethod
    def token(self) -> str: ...

    @abstractmethod
    def change(self, project: str, number: int) -> tuple[dict, list[dict]]: ...

    @abstractmethod
    def branch(self, project: str, branch: str) -> tuple[dict, list[dict]]: ...

    @abstractmethod
    def open_changes(self, project: str, source: str) -> list[int]: ...

    @abstractmethod
    def collect(self, project: str, run: dict, out: Path, entry: dict, seen: set) -> None: ...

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
