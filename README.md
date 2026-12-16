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

- Linux, `make`, `git`, Python 3.12+ with `venv` (Debian/Ubuntu: `python3-venv`), Node.js
  (current LTS) and npm to build the frontend; `make setup` needs PyPI and npm reachable
- For real agents: terok with podman, and an account for the agent CLI you use
- Optional: a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway for the
  compute bridge

## Start

```
git clone https://github.com/timhanel00-bot/agentDashboard.git && cd agentDashboard
make setup            # once: virtualenv in ~/.local/share/agentDashboard/venv, npm install
make build            # the frontend the server serves
bin/agentDashboard    # serves http://127.0.0.1:8737
```

`make setup` picks the newest `python3.12`+ on PATH (`make setup PYTHON=...` to choose) and
installs the checkout editable into `~/.local/share/agentDashboard/venv`, one venv for every
checkout: the last checkout that ran `make setup` is the code that runs. For a second checkout
use its own venv: `make setup VENV=$PWD/.venv` and `AGENT_DASHBOARD_VENV=$PWD/.venv bin/agentDashboard`. `bin/agentDashboard --port N` picks another port. `TEROK_PYTHON= bin/agentDashboard` runs with
the fake runtime only. Development: `make check` (linters and tests), `make e2e` (browser
walk-through, see `docs/DEVELOPING.md`).

### With conda or micromamba

The env needs Python 3.12+, Node.js (with npm), `make` and `git`, all from conda-forge; terok
can be installed in the same env (podman comes from the system):

```
micromamba create -n dashboard -c conda-forge "python>=3.12" nodejs make git
micromamba activate dashboard
```

Into an env that already exists (for example the one terok is in), add what is missing:

```
micromamba install -n <env> -c conda-forge nodejs make git
```

The dashboard never imports terok: it runs a small helper with the Python that has terok
installed, which it reads from the first line (`#!...`) of the `terok` command on `PATH`. So
install terok into the env and start the dashboard from
the activated env. To start it without activating, set `TEROK_PYTHON` to that Python: the
interpreter in which `import terok` works, not a path to terok itself; with terok in the env
that is `TEROK_PYTHON=$CONDA_PREFIX/bin/python`. Then choose where the dashboard's own packages go:

- **Own venv (default, recommended).** Built from the env's Python; the dashboard's packages
  cannot clash with terok's.
  ```
  make setup && make build
  bin/agentDashboard
  ```
- **Directly in the env.** No extra venv; the dashboard's and terok's packages share the env, so
  a version conflict between them is possible.
  ```
  make setup VENV=$CONDA_PREFIX && make build
  AGENT_DASHBOARD_VENV=$CONDA_PREFIX bin/agentDashboard
  ```

## First use

Open the page: you are in a project called `empty_project` with its orchestrator in the
middle. Press Start on the orchestrator (on its card, or in the inspector after selecting it)
and talk to it with "Open chat". There is nothing to set up first. The very first Start of a
project prepares its terok project in the background (a second or so; the card shows the
progress). If terok's credential vault is locked, the card says so: run `terok vault unlock`
in a terminal and press Start again. Without terok, everything runs on the fake runtime.

## Tour

- **Projects.** Each tab above the canvas is a project: its own canvas, agents, channels,
  messages and attention list. Click the open tab to rename it; "New project" opens a blank one
  with its own orchestrator; drag tabs to reorder. The gear on the open tab holds the project
  settings: its runtime (the fake runtime for trying things out), which terok project its
  agents run in, and Delete (after a confirmation naming what goes).
- **Agents.** A fresh project has an orchestrator in the middle. Drag a preset (Worker,
  Reviewer, ...) from the left onto the canvas, or use "New agent..." for a blank one. Select a
  card to see its settings, skills, files and messages in the inspector on the right; Start
  and Stop are there and on the card.
- **Channels.** Drag from a card's handle to another card to draw a channel. Double-click its
  label to rename it; select it to rename or delete. Agents use the `anet` command inside
  their container to send on channels; a new message nudges an idle recipient.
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
  Managers (and a RepoController for its repos) hand repos and file bundles over to their own
  level and below (`anet repo share --at`, `anet bundle place --at`), never above it.
  A top-level agent with "Reaches other projects" may also message agents of other projects
  (off by default; such agents carry a "cross-project" marker).
- **Tasks.** The automatic mode on top of the canvas. Write a to-do, drag it onto a project
  (or use its menu) and a group is made for it; drop presets on the card and the work starts:
  the highest-ranking member leads and gets the brief. Cards grow with the work, a side sheet
  shows the team, milestones and messages, and the reporter notes progress for you.
- **Skill upkeep.** The Skills view shows each skill's size and growth and marks skills above
  600 words; the skill manager both improves skills and trims them back.
- **Chat.** "Open chat" shows the transcript with tool calls, permission requests to answer,
  and the context use. Prompts sent while the agent is busy wait in a queue. The side list
  shows the messages the agent received from peers. When an agent raises a blocker it lands in
  Attention (top bar) until you resolve it.
- **Skills.** The Skills view edits the shared skill repository (with history). Assign skills
  to an agent or a group in the inspector's Skills tab. Every agent has `network-messaging`.
- **Files.** In the Files tab, drop files or name a host path to copy or link into the agent's
  workspace. Files embedded in a group reach every member; remove them in the group.
- **Compute.** The Compute view connects terok agents to containers on other machines (HPC clusters,
  GPU hosts) through a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway on
  the host: a map of machines, their environments (several containers behind one login) and the
  scopes they are offered to. Offer one to the dashboard, a project, a group or a task, then open it
  for a task in the Bridge menu on its card. See [docs/compute-bridge.md](docs/compute-bridge.md).
- **Open in Terminal.** A shell in a terok agent's workspace (node actions) or in a bridge's
  container (Compute view).
- **Theme.** Light/dark switch in the top right.

## terok

- The dashboard calls terok's own Python (found automatically; override with `TEROK_PYTHON`).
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

Open **Dashboard settings** (the gear at the right end of the header) **→ Providers**. Select the
provider you intend to use and complete its sign-in before selecting it on the agent.

| Provider | Set it up |
| --- | --- |
| **Claude Code** | Click **Sign in** to open Terok’s Claude sign-in. Select **Claude Code** on the agent. |
| **Codex** | Click **Sign in** and select the ChatGPT account you want Terok to use. Restart the agent session. The host Codex sign-in and the account in the Terok vault can differ. The dashboard’s picker can show models that the Terok account cannot use. |
| **Claude API** | Save an Anthropic API key under this provider. The dashboard stores it in the Terok vault as `anthropicapi`. Start a new Terok task with **Claude API** selected so it gets the vault route. Claude runs headless in that task and resumes its conversation across turns. |
| **OpenCode** | Start a Terok task and select it to open the sign-in terminal. Credential scope follows Terok’s OpenCode mounts. |

### Register a custom ACP adapter

1. Install the agent CLI and its ACP adapter in the Terok project image.
   Configure its account, endpoint, and credentials using the adapter’s own
   setup. The dashboard supplies a terminal sign-in for the built-in providers
   listed above.
2. Provide an executable named `terok-<id>-acp` on the task’s `PATH`. It must
   serve ACP over standard input and output in `/workspace`. Check the wrapper
   from inside the task with `command -v terok-myagent-acp`, replacing
   `myagent` with your provider ID.
3. Under **Dashboard settings → Providers → Add custom provider**, enter the
   matching ID and a display name. Then select the provider on the agent and
   start it. Use **Other…** in the model picker if you need to supply a model
   ID accepted by the adapter.

The registration adds a picker entry. The Terok image and the adapter still
own installation, credentials, endpoints, and model support. Check those
first if startup fails.

## Where state lives

- `~/.local/share/agentDashboard/`: database, skill repository, uploads, virtualenv, and
  `projects/<id>/` per project (its shared folder and, for terok, its upstream repository).
- `~/.config/agentDashboard/`: `config.yml` and your own presets.
- `default_unrestricted: true` in `config.yml` is the first value of the setting below that
  skips CLI tool approvals for new agents; saving the dashboard settings replaces it.
- `AGENT_DASHBOARD_HOME=<dir>` puts both under `<dir>` (used by the tests).

## Settings for every project

**Dashboard settings → All projects** holds what applies everywhere: the number of tokens at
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

Design and decisions: `docs/PLAN.md`. Working on the code: `docs/DEVELOPING.md`.

## License

MIT, see [LICENSE](LICENSE).
