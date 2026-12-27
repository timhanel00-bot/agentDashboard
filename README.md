# agentDashboard

A local web dashboard for a network of coding agents. Each agent is a node on a canvas; the
lines between them are message channels. You talk to an orchestrator, it hands work to the
agents it is connected to, and you watch, steer and answer them from one page.

Agents run in [terok](https://github.com/terok-ai/terok) task containers with Claude Code,
Codex, OpenCode or the Claude API. A built-in fake runtime (scripted replies) lets you try
everything without terok.

Agents can also work on HPC clusters and GPU hosts through a
[computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway: tick a target on an
agent's card and it gets that target's tools (shell, files, Slurm jobs) as an MCP server. The
dashboard grants and revokes that access per agent; see
[docs/compute-bridge.md](docs/compute-bridge.md).

Status: alpha, built for one user on one Linux machine. See [SECURITY.md](SECURITY.md).

## Requirements

- Linux with podman and Python 3.12+, and [pipx](https://pipx.pypa.io)
- An account for the agent CLI you use (Claude Code, Codex, OpenCode or a Claude API key), or an
  API key of Helmholtz Blablador, KISSKI, OpenRouter or Opper
- Optional: a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway for the
  compute bridge

## Install

```
pipx install git+https://github.com/timhanel00-bot/agentDashboard.git
agentDashboard --setup   # once
agentDashboard           # serves http://127.0.0.1:8737
```

pipx brings everything the dashboard needs, Node.js for building its frontend included. Update
with `pipx reinstall agent-dashboard`. From a clone, `pipx install .` works the same.

`agentDashboard --setup` uses the terok you already have (the `terok` on `PATH`, e.g. a pipx
terok), or installs terok 0.10.1 for the dashboard when there is none. It runs `terok setup`
only when terok reports it is needed, so running containers are left alone, and checks that
terok really runs. The dashboard runs terok exactly as your `terok` command does; when terok's
setup does not fit (after a terok update, or when another terok install ran `terok setup`), it
does not start and asks for `agentDashboard --setup`. When that happens while the dashboard runs, the
failed start offers **Set up terok**, which opens a terminal with `terok setup`.

The dashboard checks for new releases of Claude Code, Codex and OpenCode at startup or on request.
Switching providers refreshes **Attention** using the last check.
A new one appears in **Attention** with **Update** and **Discard**. An update is downloaded once for all
agents and has to start a conversation before it counts; an agent uses it from its next start on, without
a new container. **Dashboard settings → Agent programs** shows the versions and switches back to the one
before. One entry in `~/.config/agentDashboard/programs.yml` adds another program
([form](src/agent_dashboard/runtime/terok/programs.yml)). The lookup asks the [ACP
registry](https://github.com/agentclientprotocol/registry) and npm.

**Dashboard settings → Container images** rebuilds the images, for current system packages and Terok
scripts. The agents you pick there get a fresh container at their next start. It keeps `/workspace`, the
chat and the provider settings; the agent's own files elsewhere are copied to
`/workspace/from-old-container-…` first. Packages it installed and hidden folders in its home folder are
lost.

**terok not on `PATH`** (e.g. in a conda or micromamba env): name its `terok` command once;
setup saves it for later starts.

```
TEROK_PATH=<env>/bin/terok agentDashboard --setup
```

`TEROK_PATH` at a later start overrides the saved one. `agentDashboard --fake` runs without
terok (scripted replies, to try things out).

## From a checkout (development)

Needs `make`, `git`, Python 3.12+ and Node.js (`sudo apt-get install make git python3-venv
nodejs npm`, or `micromamba install -c conda-forge make git nodejs`).

```
git clone https://github.com/timhanel00-bot/agentDashboard.git && cd agentDashboard
make setup            # editable install, npm packages, frontend build, terok as --setup does
bin/agentDashboard
```

`make setup` installs into `~/.local/share/agentDashboard/venv`; `make setup VENV=<dir>` with
`AGENT_DASHBOARD_VENV=<dir> bin/agentDashboard` uses another venv. Pass `TEROK_PATH` to
`make setup` as to `--setup`. `make check` runs linters and tests, `make e2e` the browser
walk-through (see `docs/DEVELOPING.md`).

## Screenshots

The following fictional workflow showcases how agentDashboard can coordinate multiple
teams of AI agents across distributed computing resources.

In this example, Whale FM processes underwater audio recordings for a morning radio
broadcast. An orchestrator delegates tasks to specialised agent groups responsible for
noise reduction, whale call detection and broadcast preparation. Each group has access
to the computing environments it needs, from CPU-based audio processing to
GPU-accelerated classification.

The three views below illustrate how agents communicate, how terok tasks progress and
how compute resources are allocated through computeMCP.

### Canvas

Follow the message channels between agents and chat with the station director.

![Whale FM canvas with the Call Detection task expanded and the station director’s chat open](docs/screenshots/canvas-dark.png#gh-dark-mode-only)
![Whale FM canvas with the Call Detection task expanded and the station director’s chat open](docs/screenshots/canvas-light.png#gh-light-mode-only)

### Tasks

See who leads each task, how far it has progressed and what’s ready for review.

![Whale FM and Drift Atlas task board with priorities, milestones and two tasks in review](docs/screenshots/tasks-dark.png#gh-dark-mode-only)
![Whale FM and Drift Atlas task board with priorities, milestones and two tasks in review](docs/screenshots/tasks-light.png#gh-light-mode-only)

### Compute

Trace which machines each team can use and which agents have an open connection.

![Simulated computeMCP gateway linking Harbor, Pelagic GPU and Reef Studio to agents and teams](docs/screenshots/compute-dark.png#gh-dark-mode-only)
![Simulated computeMCP gateway linking Harbor, Pelagic GPU and Reef Studio to agents and teams](docs/screenshots/compute-light.png#gh-light-mode-only)

## First use

Open the page: you are in a project called `empty_project` with its orchestrator in the
middle. Press Start on the orchestrator (on its card, or in the inspector after selecting it)
and talk to it with "Open chat". There is nothing to set up first. The very first Start of a
project prepares its terok project in the background (a second or so; the card shows the
progress). If terok's credential vault is locked, the card says so: run `terok vault unlock`
(the terok the dashboard uses) in a terminal and press Start again. With `--fake`, everything runs on the fake runtime.

## Tour

- **Projects.** Each tab above the canvas is a project: its own canvas, agents, channels
  and messages. Click the open tab to rename it; "New project" opens a blank one
  with its own orchestrator; drag tabs to reorder. The gear on the open tab holds the project
  settings: its runtime (the fake runtime for trying things out), which terok project its
  agents run in, and Delete (after a confirmation naming what goes).
- **Agents.** A fresh project has an orchestrator in the middle. Drag a preset (Worker,
  Reviewer, ...) from the left onto the canvas, or use "New agent..." for a blank one. Select a
  card to see its settings, skills, files and messages in the inspector on the right; Start
  and Stop are there and on the card. "Start in plan mode" (in the inspector or a preset) makes
  Claude Code, Codex or OpenCode plan first and change nothing until you approve the plan.
- **Agent presets.** Under **Agents**, **General** holds the built-in presets and your
  shared presets. Edit a built-in preset with the pencil and reset it whenever you like.
  **Project** starts empty for each project. Choose a tab, then click **Add preset** or
  drag an agent into the list to save it there. Each tab keeps its own order.
- **Channels.** Drag from a card's handle to another card to draw a channel. Double-click its
  label to rename it; select it to rename or delete. Agents use the `anet` command inside
  their container to send on channels. Offline recipients get their messages at startup.
- **Groups and ports.** Drop an agent on another agent to make a group, or on a group to add
  it. Click a group to go inside. Channels that cross the group border appear as ports on the
  frame; wire a port to the members that should get those messages. Drag a member out of the
  frame to take it out of the group; the breadcrumb takes you back up.
- **Coordinators and managers.** Two agent options, both bounded by the hierarchy and by the
  project: an agent's scope is its siblings and everything inside sibling groups. A coordinator may message every
  node in its scope whether or not a channel is drawn (it opens dashed channels, drawn for
  30 s after each message or while it or one of its ends is selected), and changes
  nothing except restarting agents in its scope. A manager may also create, edit, delete,
  start, stop and restart agents and groups in its
  scope and add or remove channels there; it never changes itself or a manager at its own
  level, and makes managers only below its level. The orchestrator is the top-level manager.
  With the option `agents.tune` (**Capabilities → Agents**) it also chooses the model and thinking
  level of those agents, sees how full their context is and compacts it; the provider stays yours.
  Managers (and a RepoController for its repos) hand repos and file bundles over to their own
  level and below (`anet repo share --at`, `anet bundle place --at`), never above it.
  A top-level agent with "Reaches other projects" may also message agents of other projects
  (off by default; such agents carry a "cross-project" marker).
- **Repos.** Check the push, MR/PR and CI projects together. Mark network entries as **Fork**
  or **Owned** to allow agent push requests; when an agent wants to push to an entry without a
  role, Attention asks for it. **Upstream** and **Unclassified** block agent pushes.
  Branch deletion requests on those entries appear in Attention with an extra warning.
  Rename keeps the mirror, submitted branches and clone path.
  Update any saved commands and bundles that refer to the entry by its old name.
  Give the agent that publishes `repos.manage` and `repos.publish`: the orchestrator itself, or a
  RepoController it hands the work to.
  - For a fork, check `anet repo list`, then use
    `anet repo publish my-fork agents/dev/fix --project me/lib --to fix`.
    **Approve once** covers only this push. **Approve this route** also allows later
    fast-forwards from the same agent and source to that branch until revoked in Repos.
    Editing the entry or fetching a different target tip clears the approval.
    Force pushes, protected branches, recreations and deletions always need a new decision.
  - `anet repo pr open my-fork fix --to main --title "Fix parsing"` opens a change from the
    published fork branch in the project the entry names under **Merge requests in**, usually the
    upstream. The agent needs `repos.pr`, and every change request needs your approval. A
    top-level agent with **Reaches other projects** can name another project for one request
    with `--target-project team/lib`.
  - After fetching, `anet repo delete-branch my-fork fix --reason "Merged"` asks to delete
    that branch on the forge. Each deletion requires one-time approval. The dashboard refuses
    requests for the default branch and branches matching its protection rules before they
    reach Attention. `anet repo drop` only removes a submitted mirror branch.
  - Several accounts per forge: **Dashboard settings → Forge accounts** lists the accounts of each
    host, from stored tokens and, on GitHub, the logins of the GitHub CLI, and sets the **Default
    account**. **Account** in a repo's settings, or `anet repo set my-fork --account the-bot`,
    chooses another one for CI, pull requests and, with an https URL, pushes. Over SSH the key
    decides who pushes. `anet repo forge create the-bot/tool` creates a repository as its owner;
    `--account` names another one. Without a login for the account nothing is sent.
- **Tasks.** The automatic mode on top of the canvas. Write a to-do, drag it onto a project
  (or use its menu) and a group is made for it; drop presets on the card and the work starts:
  the highest-ranking member leads and gets the brief. Cards grow with the work, a side sheet
  shows the team, milestones and messages, and the reporter notes progress for you.
- **Skill upkeep.** The Skills view shows each skill's size and growth and marks skills above
  600 words; the skill manager both improves skills and trims them back.
- **Chat.** "Open chat" shows the transcript with tool calls, permission requests to answer,
  and the context use. Prompts sent while the agent is busy wait in a queue. Typing `/` lists the
  slash commands the agent's CLI offers (Codex `/plan`, `/review`, Claude skills, ...); they go
  to the CLI unchanged. The side list
  shows the messages the agent received from peers. When an agent raises a blocker it lands in
  Attention (top bar) until you resolve it. The list and its count cover all projects; the menu
  above it narrows the list to one. An expired sign-in of an agent's provider lands there
  too, with a **Sign in** button, and so does a sign-in service of terok that did not start.
- **Skills.** The Skills view edits the shared skill repository (with history). Assign skills
  to an agent or a group in the inspector's Skills tab. For standing rules, create a separate
  skill and assign it to the project in Skills. It reaches existing and future agents, including
  managers. To update an existing agent from its preset, choose **Add missing preset skills**
  in its settings and save. This preserves personal skills and permissions.
- **Files.** Two ways to give an agent host files and folders. In the *Copied in* tab, drop them or
  name a host path: the agent gets its own copy (or clone) and may change it. What is copied into
  a group reaches every member; remove it in the group. *Read-only* shares (tab, view and bundles)
  let agents read host paths without changing them.
- **Compute.** The Compute view connects terok agents to containers on other machines (HPC clusters,
  GPU hosts) through a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway on
  the host: a map of machines, their environments (several containers behind one login) and the
  scopes they are offered to. Offer one to the dashboard, a project, a group or a task, then open it
  for a task in the Bridge menu on its card. See [docs/compute-bridge.md](docs/compute-bridge.md).
- **Open in Terminal.** On an agent (node actions): **inside container** is a shell in its workspace
  with the agent's own tools; **local** is your shell in the same folder on this computer, from where
  you can start your editor. Local asks first when git settings in the workspace could start a program.
  The Repos view opens your checkout of a repo the same way, the Compute view a bridge's container.
- **Theme.** Light/dark switch in the top right.

## terok

- The dashboard runs terok as a program of its own, with terok's Python (the two cannot share
  an environment). A terok version other than 0.10.1 works with a note at start.
- Every dashboard project runs its agents in one terok project. By default the dashboard
  creates it at the first Start, named `agentdash-<project id>`, with an empty repository of
  its own and the shared folder mounted read-only at `/agentdash`; deleting the dashboard
  project deletes it again. It reuses an existing agent image instead of building one per
  project. To let the agents work in an existing terok project's repository instead, adopt it
  in the project settings (the dashboard asks before adding its mount, and never deletes an
  adopted project).
- terok's vault must be unlocked (`terok vault status`, `terok vault unlock`), otherwise
  starting an agent fails with exactly that message on the card.
- Starting a task takes a while; the card shows terok's progress lines.

## Set up an agent provider

Open **Dashboard settings** (the gear at the right end of the header) **→ Agents →
Sign-in and API keys**. Open the line of the provider you intend to use and complete its sign-in before
selecting it on the agent.

| Provider | Set it up |
| --- | --- |
| **Claude Code** | Click **Sign in** to open Terok’s Claude sign-in. Select **Claude Code** on the agent. |
| **Codex** | Click **Sign in** and select the ChatGPT account you want Terok to use. Restart the agent session. The host Codex sign-in and the account in the Terok vault can differ. The dashboard’s picker can show models that the Terok account cannot use. |
| **Claude API** | Save an Anthropic API key under this provider. The dashboard stores it in the Terok vault as `anthropicapi`. Start a new Terok task with **Claude API** selected so it gets the vault route. Claude runs headless in that task and resumes its conversation across turns. |
| **OpenCode** | Start a Terok task and select it to open the sign-in terminal. Credential scope follows Terok’s OpenCode mounts. |
| **Blablador, KISSKI, OpenRouter, Opper** | OpenCode with that provider. Click **Sign in** and paste the provider’s API key into `terok auth <provider>`; Terok keeps it in its vault. New tasks get it; the model list comes from the provider at the first start. Images built before Terok 0.10.1 lack Opper: rebuild them. |

### Register a custom ACP adapter

1. Install the agent CLI and its ACP adapter in the Terok project image.
   Configure its account, endpoint, and credentials using the adapter’s own
   setup. The dashboard supplies a terminal sign-in for the built-in providers
   listed above.
2. Provide an executable named `terok-<id>-acp` on the task’s `PATH`. It must
   serve ACP over standard input and output in `/workspace`. Check the wrapper
   from inside the task with `command -v terok-myagent-acp`, replacing
   `myagent` with your provider ID.
3. Under **Dashboard settings → Agents → Add custom provider**, enter the
   matching ID and a display name. Then select the provider on the agent and
   start it. Use **Other…** in the model picker if you need to supply a model
   ID accepted by the adapter.

The registration adds a picker entry. The Terok image and the adapter still
own installation, credentials, endpoints, and model support. Check those
first if startup fails.

## Where state lives

- `~/.local/share/agentDashboard/`: database, skill repository, uploads, virtualenv, and
  `projects/<id>/` per project (its presets, shared folder and, for terok, upstream repository).
- `~/.config/agentDashboard/`: `config.yml` and your General presets.
- `default_unrestricted: true` in `config.yml` is the first value of the setting below that
  skips CLI tool approvals for new agents; saving the dashboard settings replaces it.
- `AGENT_DASHBOARD_HOME=<dir>` puts both under `<dir>` (used by the tests).

## Settings for every project

**Dashboard settings → Agents** holds what applies everywhere: the number of tokens at
which agents are auto-compacted, and the tool approvals, provider, model, effort and compute
targets of new agents. A project can set its own values in its **project settings** (or while you create it);
whatever it leaves empty follows the dashboard settings, also when those change later.
Changed defaults for new agents leave existing agents as they are.

## Backup and restore

**Dashboard settings → Backup** saves every project with the dashboard settings, skills and
presets; **project settings → Backup** saves all nodes of one project. Each backup is one
compressed ZIP file, by default in `~/.local/share/agentDashboard/backups/`. You choose what
goes in:

| Option | Default | Content |
| --- | --- | --- |
| Graph | on | Agents, groups, channels, project settings, shared files, repository records |
| Chats | on | Session ids only. Agents continue their conversation as long as the session files of their CLI are still on this machine. |
| Prior messages | off | The history you see: transcripts, messages with attachments, attention items |
| Workspaces | off | Every file in the agents' workspaces, and the project's repository mirrors |

Import takes a file from the list or anywhere the path picker reaches, and can restore a part of
it. A restore stops the project's agents, saves the current state to an automatic backup, and
then replaces the chosen parts. Restoring workspaces makes them exactly what they were. Agents
that are not in the backup disappear from the dashboard; their containers are kept, so restoring
the automatic backup brings them back.

Backups never contain sign-ins, API keys or the compute bridge's client credentials. Files an
agent wrote into its workspace are saved as they are, including any secrets in them, so treat a
backup with workspaces as private. Agents may go on working during an export; files they change
at that moment can be saved half-written.

## Known limits

- Local only: it binds to 127.0.0.1 and has no login.
- Terok runs the real agents. Claude API uses the headless Claude process within that runtime.
- Long channel lines inside a group may run behind other cards; their labels move off cards.
- Compute targets ticked while an agent runs reach it at its next session start; the
  computeMCP limits are in [docs/compute-bridge.md](docs/compute-bridge.md).
- An adopted terok project needs a read-only mount of the project's shared folder at
  `/agentdash`; the dashboard asks before adding it to that project's `run.podman_args` and
  recreates the agent's container once. Link embeds also take effect only when
  the container is recreated (the next start).
- Links are always read-only. Link embeds recorded as read-write by an earlier version are
  treated as read-only.
- A dead agent's kept queue lives in memory only and is lost if the dashboard restarts.
- Changing an agent's runtime after its task exists is refused, and so is changing a
  project's terok project while any of its agents has a task (use a new project instead).
- The message budget and loop brake are kept in memory and reset when the dashboard restarts.

## Tests

`make check` runs the linters and all tests. `tests/vendors` pins what each agent vendor
(Claude Code, Claude API, Codex, OpenCode) really sends: the tests replay recordings of the
real adapters and CLIs through the production session code, without containers or tokens.
`AGENT_DASHBOARD_VENDOR_IMAGE=<task image> pytest tests/vendors/test_live_vendors.py` checks the
adapters of an image live; `tests/vendors/fixtures/README.md` says how to re-record.

Working on the code: `docs/DEVELOPING.md`.

## License

MIT, see [LICENSE](LICENSE).
