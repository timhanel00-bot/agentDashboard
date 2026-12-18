---
name: repo-workflow
description: Where the dashboard's git repos are, how to clone them, branch, and hand finished work in with anet repo submit, and whom to ask for publishing. Read it before working on code from a repo the dashboard mirrors.
---

# Repos: clone, branch, submit

The dashboard keeps a read-only bare mirror of each repo of your level in the shared folder.
You never push to a forge (GitHub, GitLab) yourself and you hold no forge credential: the host
pushes only under user approval. Never switch to pushing upstream if a merge route fails.

## Find and clone

- `anet repo list` shows the repos you can see: name, clone path, default branch, last fetch,
  and branches other agents handed in (`agents/<slug>/<branch>`).
- Clone into your workspace: `git clone <clone path> <dir>`. Get updates with `git fetch` in
  that clone; the mirror is kept current by the RepoController or the user.
- If git says "dubious ownership", run
  `git config --global --add safe.directory '<clone path>'` once (the mirror belongs to the
  host's user).
- A repo may also be shared as a read-only checkout among your shared files (`anet files`).
  Read it there; to change anything, clone the mirror.

## Work

- One branch per task, created from the current default branch: `git switch -c <topic>`.
- Commit in small, reviewed steps with clear subjects. Never rewrite the default branch.
- Before handing in, rebase onto the current default branch (`git fetch`, `git rebase
  origin/<default>`) and run the tests the repo expects.

## Hand it in

- Inside your clone: `anet repo submit <repo> [<branch>]` (default: the current branch). It
  sends only the commits the mirror lacks and prints the ref, e.g. `agents/<you>/<topic>`.
- Submitting the same branch again replaces your earlier submission (normal after a rebase).
  You can never overwrite another agent's branch.
- If the submit says the mirror lacks commits your bundle builds on, `git fetch`, rebase, and
  submit again.

## Getting it published

Publishing is not your step. Tell the reviewer (or whoever gave you the task) the repo, the
ref `anet repo submit` printed, the target branch and the evidence (tests, commands, exit
codes). The reviewer sends a push request to the RepoController, which asks the host; the user
approves the push or an exact route. If nobody of that kind is connected, ask the
user.
