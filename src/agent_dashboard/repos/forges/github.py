"""GitHub: pull requests, GitHub Actions workflow runs and their job logs.

Token: with an account to act as, the one of that account, from the dashboard or the GitHub CLI
on this machine. Otherwise the host's default chosen in the dashboard (a token or an account of
the GitHub CLI), else ``AGENT_DASHBOARD_GITHUB_TOKEN``, ``GH_TOKEN`` or ``GITHUB_TOKEN``, else what
the GitHub CLI on this machine holds (``gh auth token --hostname <host>``). Read access to the
repository and its Actions is enough for CI; pull requests need write access to them.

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
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import yaml

from agent_dashboard.repos.forges.base import (
    MAX_LOG_BYTES,
    TIMEOUT_S,
    CiError,
    Forge,
    Http,
    MachineAccounts,
    job_record,
    write_log,
)
from agent_dashboard.repos.models import ChangeState

TOKEN_ENV = ("AGENT_DASHBOARD_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
FAILED = {"failure", "timed_out", "startup_failure"}


def cli_hosts_file() -> Path:
    """Where the GitHub CLI keeps its hosts and logins (the tokens may be in the keyring)."""
    if folder := os.environ.get("GH_CONFIG_DIR"):
        return Path(folder) / "hosts.yml"
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "gh" / "hosts.yml"


class GitHub(Forge):
    kind = "github"
    change_mark = "#"

    def __init__(self, host: str, account: str | None = None, token_id: str | None = None) -> None:
        super().__init__(host, account, token_id)
        self._http: Http | None = None

    def _cli_token(self, *more: str) -> str:
        gh = shutil.which("gh")
        if not gh:
            return ""
        try:
            result = subprocess.run(  # noqa: S603 - fixed argument list
                [gh, "auth", "token", "--hostname", self.host, *more],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return result.stdout.strip() if result.returncode == 0 else ""

    def machine_token(self, login: str) -> tuple[str, str] | None:
        token = self._cli_token("--user", login)
        return (token, f"GitHub CLI ({login})") if token else None

    def machine_accounts(self) -> MachineAccounts:
        """The logins in the CLI's own list. ``gh auth status`` names them too, but asks GitHub
        about each one first, which takes seconds and fails offline."""
        try:
            found = yaml.safe_load(cli_hosts_file().read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            return MachineAccounts([], None)
        entry = found.get(self.host) if isinstance(found, dict) else None
        if not isinstance(entry, dict) or not shutil.which("gh"):
            return MachineAccounts([], None)
        active = entry.get("user")
        users = entry.get("users")
        logins = [active] if active else []
        # Before gh 2.40 there is only the one ``user``.
        logins += [u for u in users if u != active] if isinstance(users, dict) else []
        if any(os.environ.get(name) for name in TOKEN_ENV):
            active = None  # the environment's token comes first
        return MachineAccounts([str(u) for u in logins], active)

    def fallback_token(self) -> tuple[str, str]:
        for name in TOKEN_ENV:
            if os.environ.get(name):
                return os.environ[name].strip(), f"environment ({name})"
        if token := self._cli_token():
            return token, "GitHub CLI"
        raise CiError(
            f"no GitHub token for {self.host}; the user enters one in the dashboard's settings "
            "(Forge accounts) or runs `gh auth login`"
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

    # ------------------------------------------------------------------ writing

    def login(self) -> str:
        return self.http.get("user")[0]["login"]

    def fork_of(self, project: str) -> str:
        try:
            data, _ = self.http.get(f"repos/{project}")
        except Exception:  # noqa: BLE001 - only shown on the card
            return ""
        return ((data or {}).get("parent") or {}).get("full_name") or ""

    def branch_sha(self, project: str, branch: str) -> str:
        data, _ = self.http.get(f"repos/{project}/branches/{quote(branch, safe='')}")
        return data["commit"]["sha"]

    def read_change(self, project: str, number: int) -> ChangeState:
        pull, _ = self.http.get(f"repos/{project}/pulls/{number}")
        return ChangeState(
            number=number,
            title=pull["title"],
            # GitHub keeps the line ends of its web editor.
            body=(pull.get("body") or "").replace("\r\n", "\n"),
            state="merged" if pull.get("merged") else pull["state"],
            draft=bool(pull.get("draft")),
            author=(pull.get("user") or {}).get("login") or "",
            source=(pull["head"].get("label") or pull["head"]["ref"]),
            target=pull["base"]["ref"],
            sha=pull["head"]["sha"],
            web_url=pull.get("html_url") or "",
        )

    def open_change(
        self, project: str, own: str, source: str, target: str, title: str, body: str, draft: bool
    ) -> tuple[int, str]:
        head = source if own.lower() == project.lower() else f"{own.split('/')[0]}:{source}"
        pull = self.http.send(
            "POST",
            f"repos/{project}/pulls",
            {"head": head, "base": target, "title": title, "body": body, "draft": draft},
        )
        return pull["number"], pull["html_url"]

    def edit_change(
        self, project: str, number: int, title: str | None, body: str | None, target: str | None
    ) -> str:
        fields = {"title": title, "body": body, "base": target}
        sent = {k: v for k, v in fields.items() if v is not None}
        return self.http.send("PATCH", f"repos/{project}/pulls/{number}", sent)["html_url"]

    def close_change(self, project: str, number: int) -> str:
        path = f"repos/{project}/pulls/{number}"
        return self.http.send("PATCH", path, {"state": "closed"})["html_url"]

    def comment(self, project: str, number: int, body: str) -> str:
        path = f"repos/{project}/issues/{number}/comments"
        return self.http.send("POST", path, {"body": body})["html_url"]

    def approve(self, project: str, number: int, sha: str, body: str) -> str:
        review = {"event": "APPROVE", "commit_id": sha, "body": body}
        return self.http.send("POST", f"repos/{project}/pulls/{number}/reviews", review)["html_url"]

    def automerge(self, project: str, number: int, sha: str, method: str) -> str:
        pull, _ = self.http.get(f"repos/{project}/pulls/{number}")
        url = (
            "https://api.github.com/graphql"
            if self.host == "github.com"
            else f"https://{self.host}/api/graphql"
        )
        query = (
            "mutation($pull: ID!, $method: PullRequestMergeMethod!, $sha: GitObjectID!) {"
            " enablePullRequestAutoMerge(input: {pullRequestId: $pull, mergeMethod: $method,"
            " expectedHeadOid: $sha}) { clientMutationId } }"
        )
        variables = {"pull": pull["node_id"], "method": method.upper(), "sha": sha}
        answer = self.http.send("POST", url, {"query": query, "variables": variables})
        if errors := (answer or {}).get("errors"):
            raise CiError("GitHub refused: " + "; ".join(str(e.get("message")) for e in errors))
        return pull["html_url"]

    def merge(self, project: str, number: int, sha: str, method: str) -> str:
        path = f"repos/{project}/pulls/{number}/merge"
        self.http.send("PUT", path, {"merge_method": method, "sha": sha})
        return ""

    def read_repo(self, path: str) -> dict[str, Any] | None:
        try:
            data, _ = self.http.get(f"repos/{path}")
        except CiError as exc:
            if exc.status == 404:
                return None
            raise
        return {
            "path": data["full_name"],
            "archived": bool(data.get("archived")),
            "private": bool(data.get("private")),
            "url": data.get("html_url") or "",
        }

    def create_repo(self, path: str, private: bool, description: str, login: str) -> str:
        owner, name = path.split("/", 1)
        where = "user/repos" if owner.lower() == login.lower() else f"orgs/{owner}/repos"
        made = self.http.send(
            "POST", where, {"name": name, "private": private, "description": description}
        )
        return made["html_url"]

    def archive_repo(self, path: str, archived: bool) -> str:
        return self.http.send("PATCH", f"repos/{path}", {"archived": archived})["html_url"]

    def delete_repo(self, path: str) -> None:
        self.http.send("DELETE", f"repos/{path}", {})
