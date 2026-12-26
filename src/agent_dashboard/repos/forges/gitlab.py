"""GitLab: merge requests, pipelines (with child and downstream pipelines) and job traces.

Token: the one the user entered in the dashboard for the host, else
``AGENT_DASHBOARD_GITLAB_TOKEN``, ``GITLAB_TOKEN`` or ``GITLAB_PRIVATE_TOKEN`` of the dashboard's
environment. It needs Pipeline
Read and Job Read (or ``read_api``) on the project and its downstream projects; merge requests
need ``api``, or with a fine-grained token Merge request write on the project they are opened in.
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
from agent_dashboard.repos.models import ChangeState

TOKEN_ENV = ("AGENT_DASHBOARD_GITLAB_TOKEN", "GITLAB_TOKEN", "GITLAB_PRIVATE_TOKEN")


def _q(project: str | int) -> str:
    return quote(str(project), safe="")


class GitLab(Forge):
    kind = "gitlab"
    change_mark = "!"

    def __init__(self, host: str, account: str | None = None, token_id: str | None = None) -> None:
        super().__init__(host, account, token_id)
        self._http: Http | None = None

    def fallback_token(self) -> tuple[str, str]:
        for name in TOKEN_ENV:
            if os.environ.get(name):
                return os.environ[name].strip(), f"environment ({name})"
        raise CiError(
            f"no GitLab token for {self.host}; the user enters one in the dashboard's settings "
            "(Forge accounts)"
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

    # ------------------------------------------------------------------ writing

    def login(self) -> str:
        return self.http.get("user")[0]["username"]

    def fork_of(self, project: str) -> str:
        try:
            data, _ = self.http.get(f"projects/{_q(project)}")
        except Exception:  # noqa: BLE001 - only shown on the card
            return ""
        return ((data or {}).get("forked_from_project") or {}).get("path_with_namespace") or ""

    def branch_sha(self, project: str, branch: str) -> str:
        data, _ = self.http.get(f"projects/{_q(project)}/repository/branches/{_q(branch)}")
        return data["commit"]["id"]

    def _mr(self, project: str, number: int) -> str:
        return f"projects/{_q(project)}/merge_requests/{number}"

    def read_change(self, project: str, number: int) -> ChangeState:
        detail, _ = self.http.get(self._mr(project, number))
        return ChangeState(
            number=number,
            title=detail["title"],
            body=detail.get("description") or "",
            state="open" if detail["state"] == "opened" else detail["state"],
            draft=bool(detail.get("draft")),
            author=(detail.get("author") or {}).get("username") or "",
            source=detail["source_branch"],
            target=detail["target_branch"],
            sha=detail["sha"],
            web_url=detail.get("web_url") or "",
        )

    def open_change(
        self, project: str, own: str, source: str, target: str, title: str, body: str, draft: bool
    ) -> tuple[int, str]:
        if draft and not title.lower().startswith("draft:"):
            title = f"Draft: {title}"
        fields = {
            "source_branch": source,
            "target_branch": target,
            "title": title,
            "description": body,
        }
        if own.lower() != project.lower():
            fields["target_project_id"] = self.http.get(f"projects/{_q(project)}")[0]["id"]
        made = self.http.send("POST", f"projects/{_q(own)}/merge_requests", fields)
        return made["iid"], made["web_url"]

    def edit_change(
        self, project: str, number: int, title: str | None, body: str | None, target: str | None
    ) -> str:
        fields = {"title": title, "description": body, "target_branch": target}
        sent = {k: v for k, v in fields.items() if v is not None}
        return self.http.send("PUT", self._mr(project, number), sent)["web_url"]

    def close_change(self, project: str, number: int) -> str:
        sent = {"state_event": "close"}
        return self.http.send("PUT", self._mr(project, number), sent).get("web_url", "")

    def comment(self, project: str, number: int, body: str) -> str:
        self.http.send("POST", f"{self._mr(project, number)}/notes", {"body": body})
        return ""

    def approve(self, project: str, number: int, sha: str, body: str) -> str:
        self.http.send("POST", f"{self._mr(project, number)}/approve", {"sha": sha})
        if body:
            self.comment(project, number, body)
        return ""

    def _merge(self, project: str, number: int, sha: str, method: str, **more: Any) -> str:
        if method == "rebase":
            raise CiError("GitLab has no rebase merge per request; use merge or squash")
        fields = {"sha": sha, "squash": method == "squash", **more}
        self.http.send("PUT", f"{self._mr(project, number)}/merge", fields)
        return ""

    def automerge(self, project: str, number: int, sha: str, method: str) -> str:
        # Both names of the option: an unknown one is ignored, and without it GitLab would
        # merge at once.
        wait = {"auto_merge": True, "merge_when_pipeline_succeeds": True}
        return self._merge(project, number, sha, method, **wait)

    def merge(self, project: str, number: int, sha: str, method: str) -> str:
        return self._merge(project, number, sha, method)

    def read_repo(self, path: str) -> dict[str, Any] | None:
        try:
            data, _ = self.http.get(f"projects/{_q(path)}")
        except CiError as exc:
            if exc.status == 404:
                return None
            raise
        return {
            "path": data["path_with_namespace"],
            "archived": bool(data.get("archived")),
            "private": data.get("visibility") != "public",
            "url": data.get("web_url") or "",
        }

    def create_repo(self, path: str, private: bool, description: str, login: str) -> str:
        owner, name = path.rsplit("/", 1)
        fields: dict[str, Any] = {
            "path": name,
            "name": name,
            "visibility": "private" if private else "public",
            "description": description,
        }
        if owner.lower() != login.lower():
            fields["namespace_id"] = self.http.get(f"namespaces/{_q(owner)}")[0]["id"]
        return self.http.send("POST", "projects", fields)["web_url"]

    def archive_repo(self, path: str, archived: bool) -> str:
        verb = "archive" if archived else "unarchive"
        return self.http.send("POST", f"projects/{_q(path)}/{verb}", {}).get("web_url", "")

    def delete_repo(self, path: str) -> None:
        self.http.send("DELETE", f"projects/{_q(path)}", {})
