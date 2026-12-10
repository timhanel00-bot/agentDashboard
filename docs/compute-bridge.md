# Compute bridge (computeMCP)

The Bridge fold-out on a terok agent's card gives that agent compute targets (HPC clusters, GPU
hosts) through a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway on the
dashboard's host. computeMCP 0.2.0 or newer is required (multi-job Slurm targets).

```
 agent container (terok)                 dashboard host                    target
 ┌──────────────────────┐   HTTP    ┌─────────────────────┐   SSH    ┌───────────────┐
 │ claude / codex / ... │──────────▶│ computeMCP-gateway  │─────────▶│ login node    │
 │  └ MCP server        │ token per │  one route / target │  route   │  container /  │
 │    compute-<target>  │ (agent,   └─────────────────────┘          │  Slurm jobs   │
 └──────────────────────┘  target)            ▲                      └───────────────┘
                                              │ operator token
                                     agentDashboard (enroll, approve, revoke)
```

## What a click does

- **Tick** a target: the dashboard sends the enrollment handshake for a client named
  `agentdash-<agent>-<target>-<random>`, allowed exactly that target, and approves exactly
  that request with the operator token. The click is the approval. It then connects the
  target's route unless it is already up. Multi-job Slurm targets give the client one
  private job (`job_limits`).
- **Untick**: the dashboard ends the client's sessions, cancels its own private jobs, removes
  its `[clients.*]` block and token line from the gateway's files and reloads the gateway.
  The route stays up for other agents.
- **Sessions**: every session the agent starts gets one stdio MCP server per ticked target
  (`compute-<target>`). ACP agents (claude, codex, opencode) get it through ACP
  `mcp_servers`; Claude API agents get it through `--mcp-config`. A target ticked while the
  agent runs reaches it at its next session start (restart the agent to use it now).
- **Kept open**: while ticked, a dropped route is reconnected (at most once a minute) and a
  client the gateway lost is enrolled again. A target with `interactive_auth` is never
  connected without you: the agent gets an attention item and the fold-out asks for the
  second factor. The factor goes to the gateway for this one login and is not stored.
- **Deleting** an agent revokes all its clients.

## Which agents get a target

| Level | Where | What it does |
|---|---|---|
| Dashboard | Dashboard settings → All projects | targets new agents start with |
| Project | Project settings → Agents | the project's own choice instead; "none" is possible |
| Agent | Bridge fold-out, or the agent's settings | what this agent really has |

The first two are copied into an agent when it is created. Changing them never opens or closes a
target for an agent that exists already; **Use the project's setting** does that for one agent.

## Set up the host

The gateway is set up **once per host**. Containers never need an installation of their own: the
dashboard mounts the client into them.

1. In an agent's Bridge fold-out (or the create dialog) click **Set up computeMCP on this
   host**. The confirmation lists the paths it writes to. The dashboard installs the tested
   computeMCP into `~/.local/share/agentDashboard/compute-gateway/`, writes the gateway's
   configuration with enrollment allowed to `~/.config/computeMCP-gateway/`, and starts the user
   service `agentdash-compute-gateway`. An existing configuration is used unchanged; an existing
   `compute-mcp-gateway` service is started instead.
2. In **Dashboard settings → Compute bridge** click **Add a compute target** and choose where
   the host comes from:
   - **Host from my SSH configuration**: type the name you use with `ssh`. If you tick the box
     next to the file's path, the dashboard reads that file once and suggests its `Host` names.
   - **Enter a host by hand**: host name, port, user, login key path and jump host, plus the
     host key fingerprint, which is required here. Nothing else can be set: free SSH options could run commands or open ports.
     The host is written to the gateway's own `~/.config/computeMCP-gateway/ssh_config`, never
     to your file. A gateway set up before this feature existed must restart once for it; the
     dashboard asks first, because a restart stops the containers the gateway runs on Docker and
     Apptainer hosts.

**Host key.** computeMCP 0.2.0 does not check `~/.ssh/known_hosts`. Without a fingerprint it logs
in to whatever answers under the host's name, which lets somebody between you and the host pose
as it. Give the fingerprint also for hosts from your SSH configuration. For a target added
without one, put `route_host_key_sha256 = "SHA256:..."` under `[targets.<name>]` in its file and
reload the gateway. `ssh-keygen -l -F <host name>` shows the key of a host you have logged in to
before. Jump hosts cannot be pinned yet.

The gateway logs in once a target is ticked and builds a container there. The **key for the
container** is a separate key, by default `~/.config/computeMCP-gateway/container_key`; you can
choose another path, and an existing file is used as it is. The container's own host key is not
pinned (computeMCP's default); to pin it, set `host_key_sha256` in `systems/<name>.toml`.

**Remove** unticks a target for every agent, revokes their access and renames its file to
`systems/<name>.toml.removed`. The container and its files stay on the host. To change a target,
remove it and add it again, or edit its file and reload the gateway.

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
   `pipx install git+https://github.com/psychocoderHPC-bot/computeMCP@23713eac276e335bba89dc87d209079f8cb758a0`
   (0.2.0, the commit the dashboard is tested against).
2. Run `computeMCP-gateway --bootstrap` once. It writes `config.toml`, `tokens.toml` and
   `operator.token` to `~/.config/computeMCP-gateway/`. Or start from
   [examples/computemcp](examples/computemcp) (hal: a GPU host with Docker; rosi: a Slurm
   cluster with Apptainer, a second factor and multi-job). Replace every `REPLACE_*`.
3. Set `allow_enrollment = true` under `[server]`.
4. Start it: `systemctl --user enable --now compute-mcp-gateway` (the unit ships with
   computeMCP), or `computeMCP-gateway --no-console` in a terminal.
5. Optional: the client kit is built from that same commit. To use another one, name a
   checkout or a pip requirement: `AGENT_DASHBOARD_COMPUTEMCP_SRC=~/src/computeMCP` or
   `AGENT_DASHBOARD_COMPUTEMCP_SRC='git+https://github.com/psychocoderHPC-bot/computeMCP@<ref>'`.
   Use the same version as the gateway.

### Dashboard settings (environment)

| Variable | Default | Meaning |
| --- | --- | --- |
| `AGENT_DASHBOARD_COMPUTEMCP_CONFIG` | `$XDG_CONFIG_HOME/computeMCP-gateway` | The gateway's config directory (`config.toml`, `tokens.toml`, `operator.token`). Agents can never read it (file policy). |
| `AGENT_DASHBOARD_COMPUTEMCP_URL` | `http://127.0.0.1:2222` | The gateway as the dashboard reaches it. |
| `AGENT_DASHBOARD_COMPUTEMCP_CONTAINER_URL` | `http://host.containers.internal:<port>` | The gateway as a task container reaches it. |
| `AGENT_DASHBOARD_COMPUTEMCP_TOKEN` | contents of `operator.token` | The operator token. |
| `AGENT_DASHBOARD_COMPUTEMCP_SRC` | `git+https://github.com/psychocoderHPC-bot/computeMCP@23713ea…` (0.2.0) | computeMCP the client kit is built from: a checkout path or a pip requirement. |

## Set up a project

Dashboard-made terok projects: tick a target, or switch the bridge on under Project settings;
the dashboard confirms once, then

- builds the **client kit** in its state directory (`compute-kit/`: a wheelhouse with
  computeMCP and pip, and the `computemcp-mcp` launcher; needs the network once),
- adds a read-only mount of it at `/opt/agentdash-compute` to `run.podman_args`,
- adds the Shield grant `localhost:<port>` to `shield.allow` (the gateway on the host),
- recreates the panel's agent's container now and the others at their next start.

The first MCP server start in a container makes a venv from the kit, offline, in
`~/.local/share/agentdash-compute`; later starts reuse it.

Adopted terok projects are never edited: the fold-out shows the two `project.yml` entries to
add by hand.

## Differences from terok-slurm-bridge

- No tmux sessions or terminal windows: the gateway holds the SSH routes, and a second factor
  is typed into the fold-out.
- Every agent has its own client, token and sessions at the gateway. Only the gateway's SSH route
  to a target is common to them; unticking revokes that agent's client and leaves the route up.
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
- **New targets need a session restart**: MCP servers are fixed when a session starts.
- **Quota**: a job in `submission_unknown` keeps its slot until the operator resolves it.
- **Multi-node** Slurm jobs are not supported by computeMCP yet.
