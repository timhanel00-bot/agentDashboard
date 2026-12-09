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

## Set up the host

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
- One route per target serves every agent; unticking only revokes that agent's client.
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
- **New targets need a session restart**: MCP servers are fixed when a session starts.
- **Quota**: a job in `submission_unknown` keeps its slot until the operator resolves it.
- **Multi-node** Slurm jobs are not supported by computeMCP yet.
