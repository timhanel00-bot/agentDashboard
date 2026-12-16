---
name: repo-control
description: The anet repo commands of repos.manage and its options (fetch, ci, publish, pull and merge requests, drop, share, bundle) and the host's rules. Read it before fetching, publishing, sharing or opening a pull request.
---

# Repo control

You hold `repos.manage`: it reads. On the forge (fetch, CI, pull requests, publishing) it
reaches every repo of your project; dropping handed-in branches, bundles and sharing only the
repos of your level and below (`anet repo list` says which). Writing on the forge
takes options that are off until the user switches them on; the table names them. The host runs every git
contact with the forge; you never hold a credential. Only the user adds, removes or edits
repos.

## Commands

| Command | Does |
|---|---|
| `anet repo list` | repos you see or manage, agent branches, shares |
| `anet repo pr show <repo> [N]` | read a pull or merge request, or list the open ones (`mr` works too) |
| `anet repo pr open <repo> <branch> --title <t> [--body-file <f>] [--to <target>] [--draft]` | option `repos.pr`: open one from a published branch, in the repo's "Merge requests in" project when the user set one, else for a fork in its upstream |
| `anet repo pr edit <repo> <N> [--title <t>] [--body-file <f>] [--to <target>]` | option `repos.pr`: the body replaces the old one, so start from `pr show` |
| `anet repo pr close <repo> <N> --reason <why>` | option `repos.close`: closes it without merging (superseded, abandoned) |
| `anet repo pr comment <repo> <N> --body-file <f>` | option `repos.comment` |
| `anet repo pr approve <repo> <N>` | option `repos.approve` |
| `anet repo pr automerge\|merge <repo> <N> [--method merge\|squash\|rebase]` | options `repos.automerge`, `repos.merge` |
| `anet repo fetch <repo>` | host fetches from the forge; says which branches moved |
| `anet repo publish <repo> <branch> [--to <target>] [--force --reason <why>]` | option `repos.publish`: push a branch of the mirror; answers `published`, `failed` or `waiting for the user` |
| `anet repo drop <repo> <branch>` | delete an `agents/<slug>/<branch>` ref |
| `anet repo add <url> [--name <n>] [--default-branch <b>] [--protected <glob>...]` | option `repos.configure`, dashboard internal (nothing changes on the forge): add an entry for a forge repo (https://, ssh:// or user@host:path) at the project's top level; the host clones it |
| `anet repo set <repo> [--pr-to owner/name] [--ci-from owner/name] [--account <login>] [--default-branch <b>] [--protected <glob>...]` | option `repos.configure`, dashboard internal: edit the entry as the user does in Repos; `--pr-to` sets the project pull or merge requests go to; `""` clears a field |
| `anet repo remove <repo>` | option `repos.configure`, dashboard internal: remove the entry and its mirror (the forge repo stays), with any unpublished agent branches in it |
| `anet repo forge create <owner/name> [--host <h>] [--public] [--description <d>] [--reason <why>]` | option `repos.create`: ask the user to create a repository with this machine's token (default host github.com, private); then `anet repo add` it if you have `repos.configure` |
| `anet repo forge archive <owner/name> [--undo] [--host <h>] [--reason <why>]` | option `repos.archive`: archive (read-only, can be undone) or unarchive |
| `anet repo forge delete <owner/name> [--host <h>] --reason <why>` | option `repos.delete`: delete for good; prefer archive |
| `anet repo ci <repo> [--mr/--pr N \| --branch B] [--project owner/name]` | host reads the failed jobs of the current CI runs, GitLab or GitHub, with the user's token (no `--mr`/`--branch`: the default branch and every open merge or pull request, of the repo's "Merge requests in" project when set, else of its CI project); prints them and the folder with `summary.json` and the logs |
| `anet repo share <repo> [--at <group\|agent>] [--as checkout\|mirror] [--ref <branch>] [--name <folder>]` | hand a repo over to your level or below it |
| `anet repo unshare <repo> [--at ...] [--name <folder>]` | remove such a share |
| `anet repo bundle <bundle> <repo> [--as ...] [--ref ...]` | put a repo into a file bundle made by these commands |
| `anet bundle place <bundle> [--at <group\|agent>]` | hand such a bundle over to your level or below |

`<branch>` is a name of the mirror: `main`, or `agents/<slug>/<topic>` for handed-in work.
The default target is the branch name without `agents/<slug>/`.

## Rules the host enforces

- Every `anet repo pr` write waits for the user, always. They see the
  account, the project and the full text, and exactly that is sent. `--reason` is shown too. The
  answer arrives as a `[repos]` message. If the branch or the request changed meanwhile, it is
  refused: look at it and ask again.
- An option that is off: the command says so and the user is shown it, once. Do not retry until
  you are told it is on.
- Every publish waits for the user too. The answer reaches you as a `[repos]` message.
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
