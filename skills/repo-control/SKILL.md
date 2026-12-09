---
name: repo-control
description: The anet repo commands a RepoController uses (fetch, ci, publish, drop, share, unshare, bundle) and the host's publishing rules. Read it before fetching, publishing or sharing a repo.
---

# Repo control

You hold `repos.manage` for the repos of your level and below. The host runs every git
contact with the forge; you never hold a credential. Only the user adds, removes or edits
repos.

## Commands

| Command | Does |
|---|---|
| `anet repo list` | repos you see or manage, agent branches, shares |
| `anet repo fetch <repo>` | host fetches from the forge; says which branches moved |
| `anet repo publish <repo> <branch> [--to <target>] [--force --reason <why>]` | push a branch of the mirror; answers `published`, `failed` or `waiting for the user` |
| `anet repo drop <repo> <branch>` | delete an `agents/<slug>/<branch>` ref |
| `anet repo ci <repo> [--mr/--pr N \| --branch B] [--project owner/name]` | host reads the failed jobs of the current CI runs, GitLab or GitHub, with the user's token (no `--mr`/`--branch`: the default branch and every open merge or pull request of the repo's CI project); prints them and the folder with `summary.json` and the logs |
| `anet repo share <repo> [--at <group\|agent>] [--as checkout\|mirror] [--ref <branch>] [--name <folder>]` | hand a repo over to your level or below it |
| `anet repo unshare <repo> [--at ...] [--name <folder>]` | remove such a share |
| `anet repo bundle <bundle> <repo> [--as ...] [--ref ...]` | put a repo into a file bundle made by these commands |
| `anet bundle place <bundle> [--at <group\|agent>]` | hand such a bundle over to your level or below |

`<branch>` is a name of the mirror: `main`, or `agents/<slug>/<topic>` for handed-in work.
The default target is the branch name without `agents/<slug>/`.

## Rules the host enforces

- Policy `ask` (the default): every publish waits for the user. Policy `auto`: published at
  once, except a protected target (default: the default branch) or `--force`, which always
  wait. The answer of the user reaches you as a `[repos]` message.
- The push goes only to the repo's own URL. No tags, no deleting remote branches.
- The commit pushed is the one the branch pointed to when you asked.
- `--force` is force-with-lease against your last fetch. A plain push that is not a
  fast-forward fails: fetch, rebase, submit, publish again.
- `--at` names a group or agent at your level or below (your siblings and what is inside
  sibling groups); without it, your own level. Never above your level, and never above the
  repo's home.
- A checkout share is read-only and follows its ref after every fetch or submit (2 GiB limit).
  A mirror share lets the agents of that level clone and submit. Bundles the user wrote are
  never changed by an agent.
