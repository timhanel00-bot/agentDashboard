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
  and agents cannot do it either. An orchestrator may close bridges of agents in its scope.

### Scopes

The nearest scope decides. With a bridge offered to a project you can leave out one of its groups,
and offer it again to one task in that group. Offering a bridge to a group whose project already
has it changes nothing, so it is not stored. If a change of scope, or moving a task, would close
open bridges, the dashboard names them and asks first.

The same bridge settings are in four places: dashboard settings, project settings, the settings of
a group and the settings of a task. Each shows what is offered there and which scope that comes
from, the tasks that have a bridge open (with **Close**) and **New bridge**, which offers the new
bridge in that scope. The create dialog shows the bridges of the new task's scope already ticked.

The **Bridges** tab lists every bridge with its scopes, the highest scopes left out of each, and
the tasks that have it open now, apart from those that only have it switched on for when they run
again. There you can also rename it, change its scopes and remove it.

A session learns about its bridges when it starts. A bridge offered to a task *after* that needs
one restart of the agent; the Bridge menu says so and offers it.

### What opening does

- **Open**: the dashboard adds a client named `agentdash-<agent>-<bridge>-<random>`, allowed
  exactly that bridge, to the gateway's `config.toml`, reloads the gateway and connects the route
  unless it is up. The client belongs to a token the session already has. Multi-job Slurm targets
  give the client one private job (`job_limits`).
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
- **On a bridge** (Bridges tab, or an open bridge in the Bridge menu): a shell in the bridge's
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
2. Click **New bridge** in the Bridges tab or in any bridge settings, name it, and choose where the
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
**GPU access** is a separate setting: which of the host's GPUs the container may use. One host can
have several bridges with different images; each has its own container. In a Docker container the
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

Slurm clusters need site settings (partition, account, node sizes). Start from
[examples/computemcp](examples/computemcp)/systems/rosi.toml, include the file in `config.toml`
and run `systemctl --user reload agentdash-compute-gateway`.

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
- **Quota**: a job in `submission_unknown` keeps its slot until the operator resolves it.
- **Multi-node** Slurm jobs are not supported by computeMCP yet.
