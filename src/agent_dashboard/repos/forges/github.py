"""GitHub: pull requests, GitHub Actions workflow runs and their job logs.

Token: ``AGENT_DASHBOARD_GITHUB_TOKEN``, ``GH_TOKEN`` or ``GITHUB_TOKEN``, else what the GitHub
CLI on this machine holds (``gh auth token --hostname <host>``). Read access to the repository
and its Actions is enough.

Current runs: of a pull request, the newest run per workflow for its head commit; of a branch,
the newest run per workflow for the newest commit that has runs. A job log download answers
with a redirect to a signed storage URL, fetched without the token.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from agent_dashboard.repos.forges.base import (
    MAX_LOG_BYTES,
    TIMEOUT_S,
    CiError,
    Forge,
    Http,
    job_record,
    write_log,
)

TOKEN_ENV = ("AGENT_DASHBOARD_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
FAILED = {"failure", "timed_out", "startup_failure"}


class GitHub(Forge):
    kind = "github"
    change_mark = "#"

    def __init__(self, host: str) -> None:
        super().__init__(host)
        self._http: Http | None = None

    def token(self) -> str:
        for name in TOKEN_ENV:
            if os.environ.get(name):
                return os.environ[name].strip()
        gh = shutil.which("gh")
        if gh:
            try:
                result = subprocess.run(  # noqa: S603 - fixed argument list
                    [gh, "auth", "token", "--hostname", self.host],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                result = None
            if result is not None and result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        raise CiError(
            f"no GitHub token on the host for {self.host}; the user runs `gh auth login` or sets "
            "GH_TOKEN for the dashboard"
        )

    @property
    def http(self) -> Http:
        if self._http is None:
            base = (
                "https://api.github.com/"
                if self.host == "github.com"
                else f"https://{self.host}/api/v3/"
            )
            self._http = Http(
                "GitHub",
                base,
                {
                    "Authorization": f"Bearer {self.token()}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                    "User-Agent": "agent-dashboard",
                },
                "check that the token may read this repository and its Actions",
            )
        return self._http

    def pages(self, path: str, key: str | None = None, limit: int = 1000, **params: Any):
        page, seen = 1, 0
        while True:
            data, _ = self.http.get(path, dict(params, per_page=100, page=page))
            rows = data[key] if key else data
            yield from rows
            seen += len(rows)
            if len(rows) < 100 or seen >= limit:
                return
            page += 1

    # ------------------------------------------------------------------ runs

    @staticmethod
    def _run(run: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": run["id"],
            "name": run.get("name"),
            "sha": run.get("head_sha"),
            "status": run.get("conclusion") or run.get("status"),
            "web_url": run.get("html_url"),
            "attempt": run.get("run_attempt"),
        }

    @staticmethod
    def _newest_per_workflow(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        newest: dict[Any, dict[str, Any]] = {}
        for run in runs:
            key = run.get("workflow_id")
            if key not in newest or run["id"] > newest[key]["id"]:
                newest[key] = run
        return sorted(newest.values(), key=lambda r: r["id"], reverse=True)

    def _runs_for(self, project: str, sha: str) -> list[dict[str, Any]]:
        runs = list(self.pages(f"repos/{project}/actions/runs", "workflow_runs", 300, head_sha=sha))
        return [self._run(r) for r in self._newest_per_workflow(runs)]

    def change(self, project: str, number: int) -> tuple[dict, list[dict]]:
        pull, _ = self.http.get(f"repos/{project}/pulls/{number}")
        head = pull["head"]
        context = self.change_context(
            number,
            branch=head.get("ref"),
            sha=head["sha"],
            web_url=pull.get("html_url"),
            state=pull.get("state"),
            title=pull.get("title"),
            source=(head.get("repo") or {}).get("full_name"),
        )
        return context, self._runs_for(project, head["sha"])

    def branch(self, project: str, branch: str) -> tuple[dict, list[dict]]:
        data, _ = self.http.get(
            f"repos/{project}/actions/runs",
            {"branch": branch, "per_page": 30, "exclude_pull_requests": "true"},
        )
        runs = data.get("workflow_runs") or []
        if not runs:
            return self.branch_context(branch), []
        sha = max(runs, key=lambda r: r["id"])["head_sha"]
        return self.branch_context(branch, sha=sha), self._runs_for(project, sha)

    def open_changes(self, project: str, source: str) -> list[int]:
        """Open pull requests; when the repo is a fork reading its upstream, only those from the
        fork (the upstream's other pull requests are other people's work)."""
        pulls = self.pages(f"repos/{project}/pulls", limit=500, state="open")
        own = source.lower() != project.lower()
        return sorted(
            (
                p["number"]
                for p in pulls
                if not own
                or ((p.get("head") or {}).get("repo") or {}).get("full_name", "").lower()
                == source.lower()
            ),
            reverse=True,
        )

    def _log(self, project: str, job_id: int) -> bytes:
        """The job log: the API answers with a redirect to signed storage, fetched without the
        token (it must not leave the API host)."""
        try:
            with self.http.request(f"repos/{project}/actions/jobs/{job_id}/logs") as response:
                return response.read(MAX_LOG_BYTES * 4)
        except HTTPError as exc:
            location = exc.headers.get("Location") if exc.code in (301, 302, 303, 307) else None
            if not location:
                hint = " (logs are kept 90 days)" if exc.code in (404, 410) else ""
                raise CiError(f"GitHub HTTP {exc.code} for the log of job {job_id}{hint}") from None
        if urlsplit(location).scheme != "https":
            raise CiError(f"the log of job {job_id} redirects to a non-https URL")
        try:
            plain = Request(location, headers={"User-Agent": "agent-dashboard"})
            with urlopen(plain, timeout=TIMEOUT_S) as response:  # noqa: S310 - https checked
                return response.read(MAX_LOG_BYTES * 4)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise CiError(f"downloading the log of job {job_id} failed: {exc}") from None

    def collect(self, project: str, run: dict, out: Path, entry: dict, seen: set) -> None:
        if run["id"] in seen:
            return
        seen.add(run["id"])
        entry["checked_runs"].append(run)
        try:
            jobs = self.pages(
                f"repos/{project}/actions/runs/{run['id']}/jobs", "jobs", 500, filter="latest"
            )
            for job in jobs:
                if job.get("conclusion") not in FAILED:
                    continue
                if self.full(entry):
                    break
                failed_steps = [
                    s.get("name") for s in job.get("steps") or [] if s.get("conclusion") in FAILED
                ]
                record = job_record(
                    job["id"],
                    job["name"],
                    run,
                    stage=run.get("name"),
                    web_url=job.get("html_url"),
                    failure_reason=job.get("conclusion"),
                    failed_steps=failed_steps,
                    allow_failure=False,
                )
                entry["jobs"].append(record)
                try:
                    write_log(out, job["id"], job["name"], self._log(project, job["id"]), record)
                except CiError as exc:
                    record["error"] = str(exc)
                    entry["errors"].append(str(exc))
        except CiError as exc:
            entry["errors"].append(str(exc))
