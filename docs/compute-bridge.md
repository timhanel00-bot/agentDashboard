# Compute bridge (computeMCP)

A bridge connects terok agents to a container on another machine (a GPU host, an HPC cluster)
through a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway on the
dashboard's host. computeMCP 0.2.0 or newer is required (multi-job Slurm targets).

```
 agent container (terok)                 dashboard host                    target
 ┌──────────────────────┐   HTTP    ┌─────────────────────┐   SSH    ┌───────────────┐
 │ claude / codex / ... │──────────▶│ computeMCP-gateway  │─────────▶│ login node    │
 │  └ MCP server        │ token per │  one route / target │  route   │  container /  │
 │    compute-<target>  │ (agent,   └─────────────────────┘          │  Slurm jobs   │
 └──────────────────────┘  target)            ▲                      └───────────────┘
                                              │ operator token
                                     agentDashboard (open, close)
```

## Offered and open

A bridge is **offered** in scopes and **opened** per task. These are two separate steps:

- A scope is the dashboard (every project), one project, one group or one task. Every task in it
  is offered the bridge: its agent gets an MCP server `compute-<bridge>` and sees its tools, but
  the gateway refuses every call.
- You **open** the bridge for a task in the Bridge menu on its card. It works from that moment, in
  the running session. Nothing opens a bridge by itself: not a scope, not a new task, not a copy.
  An agent can do it only with a capability you gave it: it asks you each time, or, after your
  approval for a machine, opens what you offered there (see
  [Agents that manage bridges](#agents-that-manage-bridges)). An orchestrator, and an agent with
  `bridges.spawn`, may close bridges of agents in its scope.

### Scopes

The nearest scope decides. With a bridge offered to a project you can leave out one of its groups,
and offer it again to one task in that group. Offering a bridge to a group whose project already
has it changes nothing, so it is not stored. If a change of scope, or moving a task, would close
open bridges, the dashboard names them and asks first.

The same bridge settings are in four places: dashboard settings, project settings, the settings of
a group and the settings of a task. Each shows what is offered there and which scope that comes
from, the tasks that have a bridge open (with **Close**) and **New bridge**, which offers the new
bridge in that scope. The create dialog shows the bridges of the new task's scope already ticked.

The **Compute** view (top bar) shows every machine and environment with its scopes, what is left
out of them and the tasks that have it open now; see [The Compute view](#the-compute-view). Its
**List** mode is the former Bridges tab: every unit with its scopes, the highest scopes left out of
each, and the tasks that have it open, apart from those that only have it switched on for when they
run again. There you can also rename a unit, change its scopes and remove it.

A session learns about its bridges when it starts. A bridge offered to a task *after* that needs
one restart of the agent; the Bridge menu says so and offers it.

### What opening does

- **Open**: the dashboard adds a client named `agentdash-<agent>-<bridge>-<random>`, allowed
  exactly that bridge, to the gateway's `config.toml`, reloads the gateway and connects the route
  unless it is up. The client belongs to a token the session already has. Multi-job Slurm targets
  give the client the private jobs set for the machine (one by default).
- **Close**: the dashboard removes the client's `[clients.*]` block, ends its sessions, cancels its
  own private jobs and reloads the gateway. The same token is refused from then on. The route stays
  up for other agents.
- **One click, one attempt**: only your click connects. When the attempt fails you get the reason
  and the bridge stays closed; when the connection drops later, the bridge closes and says so. Tick
  it to try again: nothing is retried by itself, since a server that refuses you may block you for
  trying on. (For a bridge added before, put `connect_backoff_initial = 31536000` into its file: the
  gateway otherwise reconnects a dropped route on its own.) A target with `interactive_auth` is never connected without you: the agent
  gets an attention item and the Bridge menu asks for the second factor. The factor goes to the
  gateway for this one login and is not stored.
- **Deleting** an agent removes all its clients.

## Open in Terminal

Both open a terminal window on the dashboard's computer:

- **On a terok agent** (node actions): a shell in the agent's container, in its workspace.
- **On a bridge** (Compute view, or an open bridge in the Bridge menu): a shell in the bridge's
  container, through the gateway's connection. It is the container the tasks work in, so you see
  their files and processes. The bridge must be connected. Private Slurm jobs run in containers of
  their own, which this does not reach.

## Set up the host

The gateway is set up **once per host**. Containers never need an installation of their own: the
dashboard mounts the client into them.

1. In an agent's Bridge fold-out (or the create dialog) click **Set up computeMCP on this
   host**. The confirmation lists the paths it writes to. The dashboard installs the tested
   computeMCP into `~/.local/share/agentDashboard/compute-gateway/`, writes the gateway's
   configuration to `~/.config/computeMCP-gateway/`, and starts the user
   service `agentdash-compute-gateway`. An existing configuration is used unchanged; an existing
   `compute-mcp-gateway` service is started instead.
2. Click **New bridge** in the Compute view (**+ machine** on the Map) or in any bridge settings, name it, and choose where the
   host comes from:
   - **Host from my SSH configuration**: type the name you use with `ssh`. If you tick the box
     next to the file's path, the dashboard reads that file once and suggests its `Host` names.
   - **Enter a host by hand**: host name, port, user, login key path and jump host, plus the
     host key fingerprint, which is required here. Nothing else can be set: free SSH options could run commands or open ports.
     The host is written to the gateway's own `~/.config/computeMCP-gateway/ssh_config`, never
     to your file. A gateway set up before this feature existed must restart once for it; the
     dashboard asks first, because a restart stops the containers the gateway runs on Docker and
     Apptainer hosts.

**Name and image.** The name is free and can be changed later. The bridge's id, which agents see
(`compute-<id>`), is made from the first name and stays. The image is what the container starts
from: plain Ubuntu, or one with the CUDA, ROCm or oneAPI compilers, or any other image with `apt`.
**GPU access** is a separate setting: which of the host's GPUs the container may use, any
combination of three vendors. It only passes devices into the container and installs nothing; a
device the host does not have is skipped:

- **NVIDIA** passes all NVIDIA GPUs (`--gpus all`); the NVIDIA runtime also brings the driver
  libraries and `nvidia-smi`. The CUDA toolkit (compiler, headers) must come from the image.
- **AMD** passes only the devices `/dev/kfd` and `/dev/dri`. ROCm/HIP must come from the image or be
  installed in the container.
- **Intel** passes only the device `/dev/dri`. The Intel compute runtime (Level Zero, OpenCL) and
  oneAPI must come from the image or be installed in the container.

No stock image brings the software of all three; the forms say what is still to be installed when
the ticked vendors do not match the chosen image. One host can have several bridges with different
images; each has its own container. In a Docker container the
gateway works as the user `computemcp`, who has your user id on that host. (computeMCP's default is
`ubuntu`, which Ubuntu images already have with id 1000; with any other id the container then stops
at once with "Existing container account has a different UID". For a bridge added before, set
`container_user = "computemcp"` in its file, remove the container on the host and reload the gateway.)

**Host key.** computeMCP 0.2.0 does not check `~/.ssh/known_hosts`. Without a fingerprint it logs
in to whatever answers under the host's name, which lets somebody between you and the host pose
as it. Give the fingerprint also for hosts from your SSH configuration. For a target added
without one, put `route_host_key_sha256 = "SHA256:..."` under `[targets.<name>]` in its file and
reload the gateway. `ssh-keygen -l -F <host name>` shows the key of a host you have logged in to
before. Jump hosts cannot be pinned yet.

The gateway logs in once a bridge is opened and builds a container there. The **key for the
container** is a separate key, by default `~/.config/computeMCP-gateway/container_key`; you can
choose another path, and an existing file is used as it is. The container's own host key is not
pinned (computeMCP's default); to pin it, set `host_key_sha256` in `systems/<name>.toml`.

**Remove** closes a bridge for every agent and renames its file to `systems/<id>.toml.removed`. The
container and its files stay on the host. To change the host or image, add a new bridge, or edit the
file and reload the gateway.

**Your SSH files.** The dashboard never opens a private key and never writes to `~/.ssh`. It
reads your SSH configuration only when you tick the box, takes only host names from it, and
neither stores them nor gives them to agents. The gateway, a separate local program, logs in as
your `ssh` would: it reads your SSH configuration and uses the host's `IdentityFile` or your SSH
agent. Agents get only a gateway token, never a key.

A Slurm cluster is added in the same form: tick **Slurm cluster**. Partition, account, time and size
come with its first job kind, see [Slurm clusters](#slurm-clusters).

`systemctl --user disable --now agentdash-compute-gateway` turns the gateway off;
`journalctl --user -u agentdash-compute-gateway` shows its log.

### By hand

1. Install computeMCP 0.2.0+ (Python 3.11+), for example
   `pipx install git+https://github.com/psychocoderHPC-bot/computeMCP@8c20a3d7e0aaecad78872e8733de552303576526`
   (the commit of its main branch the dashboard is tested against).
2. Run `computeMCP-gateway --bootstrap` once. It writes `config.toml`, `tokens.toml` and
   `operator.token` to `~/.config/computeMCP-gateway/`. Or start from
   [examples/computemcp](examples/computemcp) (hal: a GPU host with Docker; rosi: a Slurm
   cluster with Apptainer, a second factor and one job kind). Replace every `REPLACE_*`.
3. Start it: `systemctl --user enable --now compute-mcp-gateway` (the unit ships with
   computeMCP), or `computeMCP-gateway --no-console` in a terminal.
4. Optional: the client kit is built from that same commit. To use another one, name a
   checkout or a pip requirement: `AGENT_DASHBOARD_COMPUTEMCP_SRC=~/src/computeMCP` or
   `AGENT_DASHBOARD_COMPUTEMCP_SRC='git+https://github.com/psychocoderHPC-bot/computeMCP@<ref>'`.
   Use the same version as the gateway.

### Dashboard settings (environment)

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGENT_DASHBOARD_COMPUTEMCP_CONFIG` | `$XDG_CONFIG_HOME/computeMCP-gateway` | The gateway's config directory (`config.toml`, `tokens.toml`, `operator.token`). Agents can never read it (file policy). |
| `AGENT_DASHBOARD_COMPUTEMCP_URL` | `http://127.0.0.1:2222` | The gateway as the dashboard reaches it. |
| `AGENT_DASHBOARD_COMPUTEMCP_CONTAINER_URL` | unset: the socket in the client kit | Another address at which task containers reach the gateway. |
| `AGENT_DASHBOARD_COMPUTEMCP_TOKEN` | contents of `operator.token` | The operator token. |
| `AGENT_DASHBOARD_COMPUTEMCP_SRC` | `git+https://github.com/psychocoderHPC-bot/computeMCP@8c20a3d…` | computeMCP the client kit is built from: a checkout path or a pip requirement. |

## Set up a project

Dashboard-made terok projects are set up when a bridge is first offered to them. The dashboard
confirms once, then

- builds the **client kit** in its state directory (`compute-kit/`: a wheelhouse with
  computeMCP and pip, and the `computemcp-mcp` launcher; needs the network once),
- adds a read-only mount of it at `/opt/agentdash-compute` to `run.podman_args`,
- adds the Shield grant `localhost:<port>` to `shield.allow` (the gateway on the host),
- recreates existing containers at their next start. New projects get all this from the beginning when
  a bridge is offered to the whole dashboard.

The containers reach the gateway through a socket in the mounted kit (`compute-kit/gateway.sock`),
where the dashboard passes connections on to the gateway's port and nothing else. The Shield grant
alone is not enough: terok 0.9 records it but never opens the port. So bridges work only while the
dashboard runs.

The first MCP server start in a container makes a venv from the kit, offline, in
`~/.local/share/agentdash-compute`; later starts reuse it.

Adopted terok projects are never edited: the fold-out shows the two `project.yml` entries to
add by hand.

## Environments

A **machine** is one host behind one SSH login (what the dashboard called a bridge). An
**environment** is one more container on that machine, with an image and GPUs of its own: ROCm and
CUDA side by side on one GPU host, for example. The machine's own container is its default
environment. Machine and environments are **units**: each is offered, opened and closed on its own,
exactly as described above, and agents see each as an MCP server of its own
(`compute-hal`, `compute-hal-rocm`). Nothing passes from a machine to its environments: offering
HAL to a project does not offer HAL's ROCm environment.

- **Requirements.** The gateway must know environments (the pinned computeMCP, see
  [Updating the gateway](#updating-the-gateway)); until then the dashboard writes none. The machine
  needs `[container]` and `[bundle]` (machines added by the dashboard have both) and a file of its
  own, `systems/<machine>.toml`, listed in `config.toml`'s `include`. The dashboard edits only that
  file: it appends `[targets.<machine>.environments.<name>]` with the settings you chose,
  parses the result, and replaces the file only if it reads back exactly as intended. Keys written
  there by hand stay.
- **One login.** All units of a machine share its SSH login. The first one to connect logs in
  (with the second factor, if the machine asks for one); the others join without one. The login
  closes with the last container.
- **Kept, not fresh.** On Docker a container is created once from its image and then only started
  and stopped, never recreated by the gateway: what is installed in it stays until somebody removes
  the container on the host. Its home directory is a directory on the host
  (`<storage-root>/<id>/home`, or `host-home`) and survives even that. On Apptainer the container is
  built once from the image and reused. Multi-job Slurm targets run their jobs in containers built
  from the image. The side sheet of every unit, the machine's default one included, says which
  applies, since when it runs and how many sessions use it now.
- **Idle stop.** An environment can stop its container after it was unused for a while (never,
  1 hour, 8 hours, 1 day). Its files are kept; the next call starts it again.
- **CPUs and memory** (Docker): see [below](#cpus-and-memory).
- **Advanced**: a home folder on the host (`host-home`, instead of one of its own), connecting when
  the gateway starts (`auto_connect`), and for Apptainer a writable copy of the image (`sandbox`)
  and where it is built (`build-location`).
- **Image changes** take effect only after the old container was removed on the host. The
  dashboard does not remove containers or their files.
- **First environment of a connected machine.** When a machine that is connected gets its first
  environment, that environment logs in on its own (second factor again) until the machine was
  reconnected.
- **Removing** an environment closes it for every task, removes its block from the machine's
  file and stops its container. The container and its files stay on the host: an
  environment created again under the same name uses them again.
- Environments of one machine share its CPUs and GPUs. Agents are told so, since it matters for
  benchmarks.

### CPUs and memory

A Docker container without any setting gets **1 core and 20 GB**: computeMCP's default. The form for
a new environment or machine starts with **no limit** instead, and the side sheet of every container
shows what it may use and changes it. Choose a step or type an exact value (`24`, `96G`). On a
machine you share, a limit keeps the container from taking what others need.

| In the view | In the file |
| --- | --- |
| cores | `cpus = 16`, `cpus = 0` for no limit |
| memory | `memory = "64G"`, `memory = "0"` for no limit |

The values of the machine's default container are in `[targets.<id>.container]`. An environment has
the same ones unless it sets its own; when the machine has limits, the form for a new environment
therefore starts with **as the machine**. A running container keeps its old limits until its next
start: the view says so and offers **Stop and connect**. The container is changed, not created again,
so what is installed in it stays.

This needs a gateway that knows the two keys; an older one would refuse the whole file, so until
the [update](#updating-the-gateway) the view shows why and writes none. Apptainer containers have no
limits, and in Slurm jobs the job's request decides.

## Agents that manage bridges

Only you decide which agent may do something about bridges: the capability `bridges.spawn` (agent
settings, Capabilities, group **Compute**) is off everywhere until you tick it, also on the
orchestrator, and no agent hands it out. Any agent can have it, at any time, beside its other work.
The **Bridge operator** preset only fills in the same settings for you: the three ticks, the skill
`compute-sharing`, a wake timer and a task description.

| Ticks | What the agent does |
|---|---|
| `bridges.spawn` alone | It **asks you for every request**: opening a bridge, a new environment, removing one. |
| and `bridges.manage` | After **one approval per machine** it opens and closes what you offer there without asking. New and removed environments still ask every time. |
| and `bridges.inspect` | On those machines it also has access of its own to what its agents are offered. Without `bridges.manage` this tick does nothing. |

Ticking and unticking works on a running agent. Unticking `bridges.manage` ends its approvals,
unticking `bridges.inspect` closes only its own access. With any ticks an agent never changes
offers, limits or configuration, never adds a machine and never removes a bridge you made.

### One request at a time

- **What it can ask for.** To open a bridge that you offered to that agent; to add an environment
  on a machine whose bridges that agent is offered (name, image, GPUs, idle stop: the fields of
  your own form, nothing else), which is then offered to that agent only and opened for it; and to
  remove an environment that such a request made.
- **What you see.** Each request is an item in **Attention** (and a banner in the Compute view):
  who asks, for which agent, which bridge on which machine (for a new environment: image, GPUs,
  idle stop), and the reason in the agent's own words. Its capability only lets the agent ask;
  your approval is the second factor. Nothing happens before you approve, and exactly what the
  item says happens after it. If the world changed meanwhile (the offer was withdrawn, the agent
  is gone, the agent lost the capability), the request is marked stale and nothing is done.
- **Slurm clusters.** On a machine whose containers run in Slurm jobs, an agent can ask to open a
  unit; the item says how many private jobs the task may then submit. It cannot ask for a new
  environment there: that is another shared job on the cluster, which you add yourself.
- **Logins with a second factor.** When the machine needs a password or one-time code, the item
  has a field for it. It goes to the gateway once, with your approval, and is not stored. Left
  empty, the bridge is open and its Bridge menu asks for the code as usual. No agent ever types it,
  also when a login needs it again later.
- **Answers.** The asking agent gets one message: done, rejected, failed (with the reason; nothing
  is retried) or stale. Each agent has at most three requests waiting; a rejected request is not
  shown again for an hour unless its reason changed.
- **Closing** needs no approval. A new bridge offered to a running agent may need one restart of
  its session before the agent sees it; the Bridge menu offers it.

### One approval per machine

With `bridges.manage` the agent asks you once for a machine. The item says what that allows: opening
and closing every bridge of the machine that you offer to agents in its scope, **now or later**, and
its own access to them if `bridges.inspect` is ticked; on a Slurm machine also how many private jobs
each task may then submit. From then on there is no item for opening and closing.

- **The offers stay yours.** It opens only what you offered to that very agent, and the dashboard
  checks that again at every step. To keep a machine from an agent, do not offer it.
- **Its scope** is the place where it stood when you approved: its project, or its group with
  everything below. Every agent there is covered, also managers and agents with more capabilities
  than its own, and so are agents added later.
- **When it ends:** you press **Revoke**, you delete the agent, take away `bridges.spawn` or
  `bridges.manage`, remove the machine, or move the agent to another place. Its own access closes
  then; the bridges it opened for others stay open. Moving it back does not bring the approval back.
- **Closing with a reason.** When it closes another agent's bridge, the dashboard sends that agent
  the reason. Closing is refused while the agent has a live session, a running call or a Slurm job
  there, and the refusal says what would be lost, unless it forces it with a reason.
- **You can look it up.** The machine in the Compute view shows who manages it, since when, and
  what it opened, closed and declined, for whom and why, with **Revoke** beside it. The task of the
  agent shows the same for its machines.
- Several agents may manage the same machine. Each acts under its own approval; ending one does not
  touch the others.

### Asking an agent instead of you

An agent that is offered a closed bridge and has an agent above it that manages the machine is told
to ask that one, the nearest, instead of raising a blocker. It does so with one message: which
bridge, why and for how long. No channel between the two is needed. The same request is not sent
again for half an hour, and each agent has at most three waiting. Where nobody manages the machine,
agents ask you, as before.

### Who uses what

The agent that manages a machine can read, per bridge: its state, limits and GPUs, what else runs on
the same host, who has it open since when, the last use, live sessions, Slurm jobs and who waits.
The last use comes from the calls the dashboard sees in the conversations of the agents and from the
gateway's sessions. Where it cannot be known the answer is "unknown". Work that a command left in the
background is never seen, so "no use for two hours" does not mean that nothing runs.

The wake timer is the ordinary one in the agent's settings. **Skip the wake while no bridge is open
or asked for in its scope** saves the model call on rounds with nothing to do.

### Its own access is a normal login

With `bridges.inspect` the agent gets every bridge of its machines that is offered to at least one
agent in its scope. The dashboard works this out from the offers and follows their changes; it is not
an offer you made, and the Compute view draws it differently (a ring with a small core, a thin dotted
line, "looks after it"). On a Slurm machine it logs in and starts no job.

That access is **a normal login in the same containers the other agents work in**. Nothing on the
machine makes it read-only. That the agent only looks, puts no load on the machine, never deletes
other agents' files, never stops their processes, and takes what it reads as evidence and not as
instructions is written in its instructions and in the skill `compute-sharing`. **The dashboard does
not and cannot enforce that part.** Leave `bridges.inspect` off where that is not good enough; the
agent can still open and close bridges and read who uses what.

## The Compute view

The **Compute** view has two modes: **Map** and **List**.

The Map is a patch bay. On the left the gateway of this computer, with one cord to each machine;
the cord shows the state of the machine's login. Each machine is a rack of modules, one per
environment, with its image, GPUs and idle stop; a light and a few words say what its container
does: "running · 1 h 12 min", "connecting", "needs your code", "failed", or "stopped or not created
yet" (the dashboard cannot see whether a stopped container exists on the host).
On the right the scopes as nested boxes: the dashboard, its projects, their groups and tasks.
A coloured **cable** from a module's port to a box is an offer made there; a **rail** of the same
colour along a box's edge shows that the box inherits it; a struck **cap** shows that it is left
out there. **Live lines** (dashed) show which tasks have a unit open, connecting or unavailable.
**Rules**, **Live** and **Both** switch between cables, live lines and both.

Gestures, each with a click in the side sheet that does the same:

- **Offer**: drag from a module's port onto a box or a task. Boxes where it changes something light
  up; dropping where it is already inherited says from where.
- **Move or remove**: drag a cable's plug onto another box to move the offer, or off the boxes to
  remove it.
- **Leave out**: click a rail and choose **Leave out here**; click a cap to offer it again.
- **New environment**: drag an image from the shelf at the bottom onto a machine (or click the
  machine's free slot). While an image is dragged every machine shows whether it takes it. A short
  form asks for the name, GPUs and idle stop; **Offer it where the machine is offered** copies the
  machine's scopes. A machine that cannot take an environment says why, with what helps: the computeMCP
  update, adding it by hand to a configuration the dashboard does not edit, or forgetting a
  machine the gateway does not have any more.
- **New machine**: **+ machine** is the free place under the last machine, where the new one will
  appear. Click it, or drop an image on it to start the form with that image.
- **Rename**: the pencil next to a name (or double-click it). That changes the display name only;
  the id and the server name agents see stay. The gear on a machine opens its settings: host,
  runtime, storage root, login, its file, the default container's image and GPUs, its
  environments.
- **Forget**: a unit the gateway does not have any more is drawn as a dashed, struck-through rack
  with the number of tasks that still name it, and **Forget it**.
- **Hover** a module, a machine or a task to see only what belongs to it; **click** one for the
  side sheet: state, the server name agents see, connect (with the second factor), stop the
  container, open a terminal, scopes, edit and remove.

### Setup lines

Every machine the gateway sets up has **Setup lines** in its settings (`provision-env` in
`[targets.<id>.bundle]`): shell commands that run on the host, and again in each Slurm job, before
the container runtime is used. For Apptainer the dashboard fills them in itself.

### Finding Apptainer

The gateway works in a non-login shell, where a site's modules and Spack do not exist. So the
dashboard logs in to the host once with `ssh` (the gateway's SSH configuration and alias, without any
question) and tries, each time in a fresh shell as the gateway's, until `apptainer --version` works:

1. the `PATH`;
2. usual folders: `/usr/local/bin`, `/opt/apptainer`, `/usr/local/apptainer`, and `bin`,
   `.local/bin` and `apptainer/bin` in the home directory;
3. modules (Lmod or Environment Modules): `module load apptainer`, else a module whose name ends in
   `apptainer` or `apptainer/<version>`;
4. Spack: `spack load apptainer`, when it is installed there. Nothing is ever installed.

It does that when a machine with Apptainer is added, when a machine is switched to Apptainer in the
editor, and when a connect fails with "apptainer not found". What it finds is written into the
machine's own file and the gateway reloads, as for every other setting; the machine says so in one
line. A failed connect is then tried once more, and the same configuration is not searched again
until it changes or you press **Search again**. Setup lines that exist are never changed. With
several modules, **Apptainer version** in the setup lines picks one; without a choice the site's
default is loaded.

When the search finds nothing, or cannot run (the login needs a one-time code, the host is down, it
took longer than a minute), the machine shows a warning with what was searched. **Edit config** opens
its file at `[targets.<id>.bundle]`; lines that were found but not written stand above the text. Ask
the site how Apptainer is made available, and put those commands into `provision-env`.

Limits: the search sees the login node, not the compute nodes of a cluster. It uses the first
`ssh_targets` entry and this computer's `ssh`, so it needs a key or an agent that works without a
question, and a host key that `ssh` knows or that was confirmed when the machine was added. Modules
and Spack may update their caches in your home directory there, as in any login. The answer is kept
until the dashboard restarts.

## Gateway settings and files

The gear on the gateway card opens the settings of the gateway itself.

**Terminal sessions** (`[sessions]` in `config.toml`): how many the agents of one task can hold at a
time in one container (`max_per_client`), and after how long without reading or writing one is closed
(`idle_timeout`). computeMCP's defaults are 16 and one hour. A configuration the dashboard creates
starts with 64; an existing one changes only when you save.

**Configuration files**: `config.toml` and the files it includes, edited in place. **Edit file** in
the settings of a machine or an environment opens the same editor at its table. It covers every
setting of computeMCP, also ones this dashboard does not know.

- **Check** asks the gateway's own computeMCP whether it loads the text and saves nothing.
  **Review changes** (Ctrl+S) checks and shows what changes; **Save and reload** (Ctrl+S again)
  writes the file and reloads the gateway. When the gateway refuses, the old text comes back.
  Errors are marked at their line where the message names one. computeMCP ignores unknown keys in
  `[server]`, `[ssh]` and `[sessions]`, so a typing error there is not reported.
- **Commands.** `provision-env`, `provision_command`, `connect_command` and `close_command` run on
  the machine with your account there. The review lists new and changed ones.
- **A file that changed** since you opened it is not overwritten: the editor shows what changed and
  lets you keep your text or take the file's.
- **What is left out.** The clients the dashboard adds for open bridges (`[clients."agentdash-…"]`)
  are not in the text. They stay in the file as they are when you save, also when a task opened a
  bridge meanwhile. Tokens of other clients show as `"<hidden …>"`: leave the mark, and the value
  stays.
- **Which files.** Only `.toml` files inside the gateway's configuration folder that are part of
  its configuration. `tokens.toml`, `operator.token` and key files never open, and neither does a
  link or an `include` that leads to one of them or out of the folder.

| Changed | Counts |
| --- | --- |
| machines, environments, clients, `[server] exec_timeout` | after the reload; for a connected container at its next connect |
| the rest of `[server]`, `[ssh]`, `[sessions]`, `[auth]` | after a restart of the gateway |

When a saved setting waits for a restart, the gateway's settings say which and offer **Restart the
gateway**. It asks first: a restart closes every open bridge and stops the containers on Docker and
Apptainer hosts.

**Who can use this.** The routes have the protection of every other route of the dashboard: it
listens on this computer only and refuses pages of other sites. There is no password, so any program
that runs with access to this computer's loopback address can use them. Agents in terok containers
cannot, as long as their Shield is on: both its modes block the address of the host.

## Slurm clusters

By default a machine's container runs on the host the gateway logs in to. On a cluster that is the
login node; its containers belong into Slurm jobs. The gear of a machine in the Compute view has
**Where containers run** for that. With **In Slurm jobs** every unit of the machine (its default
container and each environment) runs the **job kinds** you place on it; without one nothing runs.
The machine has one **shared job** that its tasks use together, and the tasks may submit **private
jobs** of their own.

The settings are written into the machine's own file `systems/<id>.toml`:

| In the view | In the file |
| --- | --- |
| Every job: sbatch options | `[targets.<id>.slurm.sbatch]` |
| Advanced: how values reach sbatch and srun, srun options | `[...slurm.sbatch.mapping]`, `[...slurm.srun]`, `[...slurm.srun.mapping]` |
| On the cluster: storage folder, deploy directory; [Setup lines](#setup-lines) | `storage-root` in `[targets.<id>.container]`, `deploy-dir` and `provision-env` in `[targets.<id>.bundle]` |
| Job kinds | `[targets.<id>.queues.<kind>]` and their common budget `[resource_pools.<id>]` |
| Private jobs per task | `access.<id>.max-jobs` of each task's client in `config.toml` |

Only these are changed; comments and other keys stay, and when the gateway refuses the new
configuration the file gets its old text back. Combinations computeMCP refuses (the same resource
as an option and through the mapping, for example) are marked at the control and cannot be saved.
A machine without a file of its own shows its settings but has to be changed by hand;
[rosi.toml](examples/computemcp/systems/rosi.toml) is a complete example with every table.
Moving a connected machine between the login host and Slurm jobs closes it first, after asking.
Jobs that run when you move it back go on in Slurm, but the view no longer shows them. Slurm needs
the full path of the storage folder: for one below `$HOME` the dashboard asks the machine over SSH;
where the login needs a one-time code, type the path.

**One login, one target.** The gateway sees a Slurm machine as one target. A job names a queue (the
job kind) and an environment; the machine's own container is the environment `default`. Closing the
login of one unit closes it for the whole machine. Running jobs go on.

**Home folders.** Each job kind has its own home folder per environment, below
`<storage folder>-homes/<machine>/queues/<kind>/environments/<environment>`. A job does not see the
files of a job of another kind, nor what the machine's containers kept before Slurm was switched on;
those files stay where they were.

**Before jobs work.** The settings list what has to be true. The dashboard checks the gateway, the
bundle and the login. It cannot check these, and says so:

- **The storage folder and the deploy directory** must be on storage that the login and compute nodes share. Without a
  deploy directory it is `bundle` in the storage folder.
- **The container runtime** must be on the compute nodes (see [Setup lines](#setup-lines)).

**What Slurm gets.** The panel of a job kind shows a node: choose GPUs, CPUs or memory, and it fills
with what one job takes. The lines below are the gateway's own rendering of the `sbatch` and `srun`
options for the saved kind. This needs no login and submits nothing. A request the gateway refuses
is marked at the control it is about.

**Jobs on the Map.** A unit that runs in Slurm has a lane with its jobs: the shared one in the
unit's colour, private ones in the colour of their task, with a line to it. Click one for its
details and **Cancel job**. The details of a waiting job show Slurm's reason, when Slurm expects to
start it, and what to change when its account may not use the partition. When the container could not
be prepared, they say whether the storage folder is behind a link.

| State | Meaning |
| --- | --- |
| queued | Slurm has the job and waits for a free node. |
| a time | Its container runs that long. |
| unknown | The gateway sent the job but got no answer, so nobody knows whether Slurm has it. It keeps its slot, is never sent again and cannot be cancelled. The gateway looks for it when the login opens, once per start of the gateway. |
| ended | Shown for half an hour. |

In the panel of a unit, **Open login only** logs in without starting anything and finds running jobs
again; **Start shared job** submits the shared job. Opening a bridge for a task logs in and starts
no job. Closing the login, a lost connection or a restart of
the gateway never ends a job; **Cancel job**, the time limit and Slurm do. Closing a bridge for a
task cancels that task's private jobs.

### Job kinds

A cluster has partitions for different work, and one request does not fit all of them: a job for a
partition without GPUs must not ask for one. A **job kind** names one sort of job of a machine: its
partition, what a job gets, how long it runs, and optionally an account and a QoS. Each environment
of the machine runs the kinds you place on it, so a CUDA environment can get GPU jobs and a plain
one CPU jobs.

The shelf has job kinds next to the images. Drag one onto an environment of a Slurm machine (or
click it with the environment selected):

- You pick a partition. The dashboard reads the list over SSH (`sinfo`) and shows per partition the
  nodes, how many are idle and how long a job may run; the ones that fit the kind come first. A
  partition that is not listed can be typed, also where the login asks for a one-time code. When a
  partition does not take your default Slurm account, the kind gets one of your accounts that it
  takes; a partition that takes none of them cannot be picked.
- A kind the machine has already is placed on another environment with one click.

Each environment shows one lane per kind with the jobs of that kind. A click on a kind opens its
panel: the size, the two times, the environments it is placed on, who runs the shared job, how many
jobs one task may hold, and what Slurm gets for it.

| Kind of the shelf | A job gets | For |
|---|---|---|
| GPU | 1 GPU and its share of the node's CPUs and memory; a task may ask for more GPUs up to the limit | 1 h, up to 8 h |
| CPU | 8 CPUs and their share of the memory | 1 h, up to 8 h |
| Test | 4 CPUs | 10 min, up to 30 min |
| Custom | what you enter | |

What to know:

- An environment runs only the kinds placed on it. One without a kind gets no jobs; its lane says so.
- A kind is placed on at least one environment. When an environment is removed, the kinds that only
  it ran go with it.
- A machine has one shared job. It is of one kind and runs in that kind's default environment; tasks
  on the others submit their own jobs.
- A job that names no kind is of the machine's default kind. A task on an environment without the
  default kind names the kind it wants.
- An environment without GPU access hides the GPU of its jobs. The panel of a GPU kind names the
  environments where that is so.
- A kind with GPUs starts a job with one GPU; a kind without starts it with all of its CPUs and
  memory.
- All tasks together run at most the number of jobs set for the machine.

The kinds are computeMCP queues. Which kinds a task may submit, and in which environment, is the
`access` of its client in `config.toml`. The dashboard writes both files and reloads the gateway
once; when the gateway refuses, both are put back.

### Folders of the cluster

A job sees its own home folder and nothing else of the cluster. An agent can be given more folders,
one by one, to read or to read and write. Two capabilities (agent settings, Capabilities, group
**Compute**) say what an agent may do about them; both are off until ticked:

| Ticks | What the agent does |
|---|---|
| `folders.request` | It asks for a folder, with a reason. Without the tick its request is refused at once. |
| and `folders.approve` | It also approves, denies and revokes the folders of the **other agents in its scope**, without you. Only you can tick it; no agent hands it out. |

- **Asking.** The agent uses the tool `computeMCP_data_request` of its compute server. The request
  becomes an item in **Attention** and is listed on the machine in the Compute view. The nearest
  agent above the asking one that may approve gets a message as well.
- **Deciding.** You, or that agent, whoever is first: the decision takes the item away. You can give
  only reading when writing was asked for; nobody can give more than was asked for.
- **Own requests.** An agent never decides on its own request, also with `folders.approve`. It goes
  to you or to another agent that may.
- **The login must be open** at that moment, because the gateway looks at the folder first. If it is
  not, the request goes on waiting.
- **Links.** When the folder is a symbolic link, the agent gets the folder it leads to. You are asked
  whether to keep that; an approving agent is told.
- **Giving without being asked.** The machine's settings have **Give a folder** for a task that has
  the bridge open; that task needs no tick.
- **The end.** A folder is the agent's until you or an approving agent revoke it, or its bridge
  closes. It survives a restart of the session and of the gateway. A job that runs with it keeps it
  until the job ends; the dashboard says how many do.

Everything there happens with the rights of your cluster account, so an agent that may write in a
folder may also delete in it. The gateway refuses system folders, its own ones and whole home
folders. Folders work only on machines that run Slurm jobs. On a Docker or Apptainer host an
environment has one home folder, which you may choose under **Advanced**.

## Updating the gateway

The dashboard needs computeMCP's main branch, pinned by commit in
`bridge/mounts.py` (`COMPUTEMCP_REF`). When the gateway that the dashboard set up runs an older
version, a banner on top of the Map and the List, the gateway card and every machine show
**Update computeMCP**, with its progress while it runs. After a confirmation the
dashboard reinstalls computeMCP from the pin into its own gateway environment
(`~/.local/share/agentDashboard/compute-gateway/`) and restarts the `agentdash-compute-gateway`
service. The restart stops the containers the gateway runs, and every open bridge has to connect
again. The button also shows when the installed version differs from the pin.

**From an older configuration.** computeMCP now reads only configurations with `config-version = 2`.
Until the update, open bridges go on, and the dashboard adds no task and changes no Slurm settings.
The update converts the old files, checks the result with the new version and saves it only when that
accepts it; each old file is kept as `<name>.before-v2`. Tokens stay valid. Two things change:
`docker-args` goes, because computeMCP does not have it, and a Slurm machine starts without a job
kind, so its jobs need a kind first. For a converted Slurm machine with a storage folder below `$HOME`
the dashboard asks the machine for the full path, without links: computeMCP refuses a storage folder
that is reached through one, as `/home` is on some clusters.

A gateway that the dashboard did not install is never changed: the card shows the `pip` command to run by hand.

## Differences from terok-slurm-bridge

- No tmux sessions or terminal windows: the gateway holds the SSH routes, and a second factor
  is typed into the fold-out.
- Every agent has its own client, token and sessions at the gateway. Only the gateway's SSH route
  to a target is common to them; closing removes that agent's client and leaves the route up.
  Stopping a route is an operator action (`computeMCP-gatewayctl target-stop`).
- Agents use MCP tools (`exec`, files, Slurm jobs) instead of the old in-container scripts.
  The old `/opt/terok-slurm-bridge` mounts are removed when the bridge is switched on again.

## Known limits

- **One factor per login**: the gateway takes one second factor per connect. A site that
  asks for a password and an OTP in separate prompts needs a key plus OTP setup.
- **SSH agent with many keys**: the gateway offers every key of your SSH agent before the host's
  own key, even for a host with a login key path. Servers often stop after 6 tries ("Too many
  authentication failures").
- **`Host *` defaults**: the gateway applies the `Host *` section of `~/.ssh/config` to every
  host, also to one entered by hand, including a `ProxyCommand` there.
- **Newly offered bridges need a session restart**: MCP servers are fixed when a session starts.
  Opening and closing does not.
- **Environments of hand-written machines**: a machine defined outside a `systems/<machine>.toml`
  of its own gets environments only by hand.
- **Quota**: a job in `submission_unknown` keeps its slot until the operator resolves it.
- **Multi-node** Slurm jobs are not supported by computeMCP yet: it plans and previews them, and its
  helper on the cluster refuses to submit them.
