"""GitLab: merge requests, pipelines (with child and downstream pipelines) and job traces.

Token: ``AGENT_DASHBOARD_GITLAB_TOKEN``, ``GITLAB_TOKEN`` or ``GITLAB_PRIVATE_TOKEN``, else the
file ``~/.config/gitlabJobs/token`` (permissions 600). It needs Pipeline Read and Job Read (or
``read_api``) on the project and its downstream projects.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from agent_dashboard.repos.forges.base import (
    CiError,
    Forge,
    Http,
    job_record,
    write_log,
)

TOKEN_ENV = ("AGENT_DASHBOARD_GITLAB_TOKEN", "GITLAB_TOKEN", "GITLAB_PRIVATE_TOKEN")
TOKEN_FILE = Path.home() / ".config" / "gitlabJobs" / "token"


def _q(project: str | int) -> str:
    return quote(str(project), safe="")


class GitLab(Forge):
    kind = "gitlab"
    change_mark = "!"

    def __init__(self, host: str) -> None:
        super().__init__(host)
        self._http: Http | None = None

    def token(self) -> str:
        for name in TOKEN_ENV:
            if os.environ.get(name):
                return os.environ[name].strip()
        if TOKEN_FILE.is_file():
            if TOKEN_FILE.stat().st_mode & 0o077:
                raise CiError(f"{TOKEN_FILE} must have permissions 600")
            token = TOKEN_FILE.read_text("utf-8").strip()
            if token:
                return token
        raise CiError(
            "no GitLab token on the host; the user sets GITLAB_TOKEN for the dashboard or writes "
            f"one to {TOKEN_FILE} (permissions 600)"
        )

    @property
    def http(self) -> Http:
        if self._http is None:
            self._http = Http(
                "GitLab",
                f"https://{self.host}/api/v4/",
                {"PRIVATE-TOKEN": self.token()},
                "check that the token may read pipelines and jobs of this and downstream projects",
            )
        return self._http

    def pages(self, path: str, **params: Any):
        page: str | None = "1"
        while page:
            rows, headers = self.http.get(path, dict(params, per_page=100, page=page))
            yield from rows
            page = headers.get("X-Next-Page") or None

    # ------------------------------------------------------------------ runs

    def _latest(self, project: str | int, ref: str) -> dict[str, Any] | None:
        rows, _ = self.http.get(
            f"projects/{_q(project)}/pipelines",
            {"ref": ref, "order_by": "id", "sort": "desc", "per_page": 1},
        )
        if not rows:
            return None
        pipeline = dict(rows[0])
        if "project_id" not in pipeline:
            detail, _ = self.http.get(f"projects/{_q(project)}/pipelines/{pipeline['id']}")
            pipeline["project_id"] = detail["project_id"]
        return pipeline

    @staticmethod
    def _run(pipeline: dict[str, Any]) -> dict[str, Any]:
        out = {k: pipeline.get(k) for k in ("id", "sha", "status", "web_url", "project_id")}
        out["name"] = pipeline.get("ref")
        return out

    def branch(self, project: str, branch: str) -> tuple[dict, list[dict]]:
        pipeline = self._latest(project, branch)
        return self.branch_context(branch), [self._run(pipeline)] if pipeline else []

    def change(self, project: str, number: int) -> tuple[dict, list[dict]]:
        detail, _ = self.http.get(f"projects/{_q(project)}/merge_requests/{number}")
        context = self.change_context(
            number,
            branch=detail["source_branch"],
            sha=detail["sha"],
            web_url=detail.get("web_url"),
            state=detail.get("state"),
            title=detail.get("title"),
        )
        roots: dict[tuple, dict] = {}
        head = detail.get("head_pipeline")
        # Merged-result pipelines have a synthetic SHA; other runs must test the head commit.
        if head and (head["sha"] == detail["sha"] or head["ref"].endswith(("/merge", "/train"))):
            head = dict(head, project_id=head.get("project_id", detail["target_project_id"]))
            roots[(head["project_id"], head["id"])] = head
        if detail.get("source_project_id") is not None:
            source = self._latest(detail["source_project_id"], detail["source_branch"])
            if source and source["sha"] == detail["sha"]:
                roots[(source["project_id"], source["id"])] = source
        runs = sorted(roots.values(), key=lambda p: p["id"], reverse=True)
        return context, [self._run(p) for p in runs]

    def open_changes(self, project: str, source: str) -> list[int]:
        # Every open merge request of the project (the token may not read a fork's id to
        # filter by source project), as gitlabJobs does.
        rows = self.pages(f"projects/{_q(project)}/merge_requests", state="opened", scope="all")
        return sorted((m["iid"] for m in rows), reverse=True)

    def collect(self, project: str, run: dict, out: Path, entry: dict, seen: set) -> None:
        key = (run["project_id"], run["id"])
        if key in seen:
            return
        seen.add(key)
        entry["checked_runs"].append(run)
        base = f"projects/{run['project_id']}"
        try:
            for job in self.pages(f"{base}/pipelines/{run['id']}/jobs", **{"scope[]": "failed"}):
                if self.full(entry):
                    break
                record = job_record(
                    job["id"],
                    job["name"],
                    run,
                    stage=job.get("stage"),
                    web_url=job.get("web_url"),
                    failure_reason=job.get("failure_reason"),
                    allow_failure=job.get("allow_failure"),
                )
                entry["jobs"].append(record)
                try:
                    trace, _ = self.http.get(f"{base}/jobs/{job['id']}/trace", raw=True)
                    write_log(out, job["id"], job["name"], trace, record)
                except CiError as exc:
                    record["error"] = str(exc)
                    entry["errors"].append(str(exc))
        except CiError as exc:
            entry["errors"].append(str(exc))
        try:
            for bridge in self.pages(f"{base}/pipelines/{run['id']}/bridges"):
                downstream = bridge.get("downstream_pipeline")
                if bridge.get("status") == "failed" or (downstream or {}).get("status") == "failed":
                    entry["triggers"].append(
                        {
                            "id": bridge["id"],
                            "name": bridge["name"],
                            "status": bridge.get("status"),
                            "web_url": bridge.get("web_url"),
                            "failure_reason": bridge.get("failure_reason"),
                            "downstream": self._run(downstream) if downstream else None,
                        }
                    )
                if downstream:
                    self.collect(project, self._run(downstream), out, entry, seen)
        except CiError as exc:
            entry["errors"].append(str(exc))
