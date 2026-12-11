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
  the running session. Nothing opens a bridge for you: not a scope, not a new task, not a copy,
  and agents cannot do it either; an agent you gave `bridges.spawn` can only ask you (see
  [Agents that ask for bridges](#agents-that-ask-for-bridges)). An orchestrator, and an agent with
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
  give the client the private jobs set for the machine (`job_limits`, one by default).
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

A Slurm cluster is added in the same form: tick **Slurm cluster** and give the partition, account
and time limit your site wants. Everything else is in the machine's settings afterwards, see
[Slurm clusters](#slurm-clusters).

`systemctl --user disable --now agentdash-compute-gateway` turns the gateway off;
`journalctl --user -u agentdash-compute-gateway` shows its log.

### By hand

1. Install computeMCP 0.2.0+ (Python 3.11+), for example
   `pipx install git+https://github.com/timhanel00-bot/computeMCP@7239f513da4733e95e0f4496785dedcbd5992903`
   (0.2.0 with environments, PR #30 of computeMCP: the commit the dashboard is tested against).
2. Run `computeMCP-gateway --bootstrap` once. It writes `config.toml`, `tokens.toml` and
   `operator.token` to `~/.config/computeMCP-gateway/`. Or start from
   [examples/computemcp](examples/computemcp) (hal: a GPU host with Docker; rosi: a Slurm
   cluster with Apptainer, a second factor and multi-job). Replace every `REPLACE_*`.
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
| `AGENT_DASHBOARD_COMPUTEMCP_SRC` | `git+https://github.com/timhanel00-bot/computeMCP@7239f51…` (0.2.0 with environments, PR #30, and the SSH agent fixes, PRs #31 to #33) | computeMCP the client kit is built from: a checkout path or a pip requirement. |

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
  file: it appends `[targets.<machine>.environments.<name>]` with `image`, `gpus` and `idle_stop`,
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

## Agents that ask for bridges

An agent you give the capability `bridges.spawn` (agent settings, Capabilities; off everywhere
until you tick it, also on the orchestrator) may ask you for compute access for
itself and the agents in its scope. The **Bridge operator** preset is made for this: it takes the
requests of its scope, checks that the need is real and asks for the smallest thing. Only you
create one or give an agent this capability; no agent hands it out.

- **What it can ask for.** To open a bridge that you offered to that agent; to add an environment
  on a machine whose bridges that agent is offered (name, image, GPUs, idle stop: the fields of
  your own form, nothing else), which is then offered to that agent only and opened for it; and to
  remove an environment that such a request made. It never changes offers, and never removes a
  bridge you made.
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
  empty, the bridge is open and its Bridge menu asks for the code as usual.
- **Answers.** The asking agent gets one message: done, rejected, failed (with the reason; nothing
  is retried) or stale. Each agent has at most three requests waiting; a rejected request is not
  shown again for an hour unless its reason changed.
- **Closing** needs no approval. A new bridge offered to a running agent may need one restart of
  its session before the agent sees it; the Bridge menu offers it.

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
  machine's scopes. Dropping an image on **+ machine** opens the form for a new machine with that
  image. A machine that cannot take an environment says why, with what helps: the computeMCP
  update, adding it by hand to a configuration the dashboard does not edit, or forgetting a
  machine the gateway does not have any more.
- **Rename**: the pencil next to a name (or double-click it). That changes the display name only;
  the id and the server name agents see stay. The gear on a machine opens its settings: host,
  runtime, storage root, login, its file, the default container's image and GPUs, its
  environments.
- **Forget**: a unit the gateway does not have any more is drawn as a dashed, struck-through rack
  with the number of tasks that still name it, and **Forget it**.
- **Hover** a module, a machine or a task to see only what belongs to it; **click** one for the
  side sheet: state, the server name agents see, connect (with the second factor), stop the
  container, open a terminal, scopes, edit and remove.

## Slurm clusters

By default a machine's container runs on the host the gateway logs in to. On a cluster that is the
login node; its containers belong into Slurm jobs. The gear of a machine in the Compute view has
**Where containers run** for that. With **In Slurm jobs** every unit of the machine (its default
container and each environment) has one **shared job** that all its tasks use, and the tasks may
submit **private jobs** of their own.

The settings are written into the machine's own file `systems/<id>.toml`:

| In the view | In the file |
| --- | --- |
| Site: partition, account, time limit, more sbatch options | `[targets.<id>.slurm.sbatch]` |
| One compute node: CPUs, GPUs, memory | `[targets.<id>.node]` |
| What a job asks for: the modes, most nodes | `[targets.<id>.allocation]` |
| Advanced: how values reach sbatch and srun, srun options | `[...slurm.sbatch.mapping]`, `[...slurm.srun]`, `[...slurm.srun.mapping]` |
| On the cluster: deploy directory, lines before the container starts | `deploy-dir` and `provision-env` in `[targets.<id>.bundle]` |
| Private jobs per task | `job_limits` of each task's client in `config.toml` |

Only these are changed; comments and other keys stay, and when the gateway refuses the new
configuration the file gets its old text back. Combinations computeMCP refuses (the same resource
as an option and through the mapping, for example) are marked at the control and cannot be saved.
A machine without a file of its own shows its settings but has to be changed by hand;
[rosi.toml](examples/computemcp/systems/rosi.toml) is a complete example with every table.
Moving a connected machine between the login host and Slurm jobs closes it first, after asking.
Jobs that run when you move it back go on in Slurm, but the view no longer shows them.

**Before jobs work.** The settings list what has to be true. The dashboard checks the gateway, the
bundle and the login. It cannot check these, and says so:

- **The gateway's state root** must be at the same absolute path on this computer and on the
  cluster's login and compute nodes ([Known limits](#known-limits)). A gateway on a laptop does not
  have that by itself, and without it every job fails to open (`registry_unreadable`).
- **The deploy directory** must be on storage that the login and compute nodes share. Without one
  it is `bundle` in the storage folder.
- **The container runtime** must be on the compute nodes; a line like `module load apptainer` can
  put it there.

**What Slurm gets.** Choose GPUs, CPUs, memory or a mode, and the node fills with what one job
takes. The lines below are the gateway's own rendering of the `sbatch` and `srun` options for the
saved settings. This needs no login and submits nothing. A request the gateway refuses is marked at
the control it is about. Jobs on several nodes can be previewed, but computeMCP cannot run them yet.

**Jobs on the Map.** A unit that runs in Slurm has a lane with its jobs: the shared one in the
unit's colour, private ones in the colour of their task, with a line to it. Click one for its
details and **Cancel job**.

| State | Meaning |
| --- | --- |
| queued | Slurm has the job and waits for a free node. |
| a time | Its container runs that long. |
| unknown | The gateway sent the job but got no answer, so nobody knows whether Slurm has it. It keeps its slot, is never sent again and cannot be cancelled. The gateway looks for it when the login opens, once per start of the gateway. |
| ended | Shown for half an hour. |

In the panel of a unit, **Open login only** logs in without starting anything and finds running jobs
again; **Start shared job** submits it with the request you chose. Opening a bridge for a task logs
in and starts the shared job with the defaults. Closing the login, a lost connection or a restart of
the gateway never ends a job; **Cancel job**, the time limit and Slurm do. Closing a bridge for a
task cancels that task's private jobs.

## Updating the gateway

Environments need computeMCP from the environments pull request, pinned by commit in
`bridge/mounts.py` (`COMPUTEMCP_REF`). When the gateway that the dashboard set up runs an older
version, a banner on top of the Map and the List, the gateway card and every machine show
**Update computeMCP**, with its progress while it runs. After a confirmation the
dashboard reinstalls computeMCP from the pin into its own gateway environment
(`~/.local/share/agentDashboard/compute-gateway/`) and restarts the `agentdash-compute-gateway`
service. The restart stops the containers the gateway runs, and every open bridge has to connect
again. The button also shows when the installed version differs from the pin. A gateway that the
dashboard did not install is never changed: the card shows the `pip` command to run by hand.

## Differences from terok-slurm-bridge

- No tmux sessions or terminal windows: the gateway holds the SSH routes, and a second factor
  is typed into the fold-out.
- Every agent has its own client, token and sessions at the gateway. Only the gateway's SSH route
  to a target is common to them; closing removes that agent's client and leaves the route up.
  Stopping a route is an operator action (`computeMCP-gatewayctl target-stop`).
- Agents use MCP tools (`exec`, files, Slurm jobs) instead of the old in-container scripts.
  The old `/opt/terok-slurm-bridge` mounts are removed when the bridge is switched on again.

## Known limits

- **Multi-job state root**: computeMCP keeps durable job state under
  `COMPUTEMCP_STATE_DIR`, and for a Slurm target that path must be the same absolute path on
  the gateway host and on the cluster's login and compute nodes. A laptop gateway does not
  have that. Options: mount the cluster's shared file system at the same path on the
  gateway host (sshfs or NFS), run the gateway on a host that has it, or leave out
  `[bundle]`/`[slurm]` and use the target as a plain single-allocation route.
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
