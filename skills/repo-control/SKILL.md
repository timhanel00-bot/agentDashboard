---
name: repo-control
description: Read before fetching, publishing, deleting branches, sharing mirrors or opening pull or merge requests through the dashboard.
---

# Repo control

Use `anet repo list` before writing. Match the entry, forge host, owner, project and branch
against the task. The push project comes from the URL. The change project defaults to the
CI project, which defaults to the push project. Check all three, especially on forks.

Never publish to someone else's upstream. Publish the reviewed branch to the designated
fork. If the requested merge route is unavailable, stop and tell the requester. Never
switch the push destination or change the entry's defaults as a workaround.

## Publish and clean up

- `anet repo fetch REPO` refreshes the mirror. Fetch before requesting a write.
- `anet repo publish REPO agents/SLUG/TOPIC --project OWNER/NAME --to BRANCH` asks the host to push the pinned
  commit. Without `--to`, the target is TOPIC. Check a new branch carefully. The forge
  may have deleted it after a merge.
- One approval covers one push. An explicit route approval also covers later fast-forwards
  by the same agent from that ref to that branch. Neither approves a merge request.
- If the branch moved, fetch, inspect, rebase and submit again. Only use
  `--force --reason WHY` for an explicitly requested rewrite. The host checks a lease.
- `anet repo delete-branch REPO BRANCH --reason WHY` asks the user to delete that exact
  fetched branch on the forge. Default and protected branches are excluded. Upstream and
  unclassified entries show a warning in Attention. Each deletion needs one-time approval.
- `anet repo drop REPO agents/SLUG/TOPIC` removes only the handed-in mirror branch.

## Review and CI

- `anet repo pr show REPO [N]` reads a change or lists open changes. `mr` works too.
- `anet repo pr open REPO BRANCH --to BASE --title TITLE --body-file FILE [--draft]`
  uses a published branch. Consult `anet repo pr open --help` for your available options.
- `anet repo pr edit|close|comment|approve|automerge|merge REPO N` each require user
  approval. An edit replaces the entire supplied field. Read it first.
- `anet repo ci REPO [--mr N | --branch BRANCH] [--project OWNER/NAME]` prints failed jobs
  and the location of their logs. Check for incomplete reports.

## Entries and sharing

`anet ctl control.list` lists your operations and arguments. Only the host contacts the
forge. Wait for a decision via the repos message before reporting success.

- With `repos.configure`, use `add`, `set` and `remove` for dashboard entries.
  `set REPO --name NAME` keeps the mirror. Removal destroys unpublished branches.
  Only the user marks an entry as fork, owned or upstream.
- `anet repo forge create|archive|delete OWNER/NAME` affects the whole forge repository. It acts as
  OWNER when the user has that account logged in; name another one with `--account LOGIN`.
- `anet repo add URL --account LOGIN` and `anet repo set REPO --account LOGIN` choose the account for
  CI, pull requests and, with an https URL, pushes. Over SSH the key decides who pushes.
- `anet repo share|unshare REPO [--at NODE]` hands over a checkout or mirror at your
  level or below. `anet repo bundle BUNDLE REPO` adds it to an agent-managed bundle.
