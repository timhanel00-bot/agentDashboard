# agentDashboard: plan and architecture

agentDashboard is a localhost web application that runs a network of AI agents. The dashboard
shows agents and groups as a graph, and the edges of that graph are the message channels the
agents may use. Where an agent runs is decided by a runtime behind one interface. The default
runtime starts each agent as a terok task; a local runtime without isolation comes later.

This file is the contract for everyone working on the project. If you need to deviate from it,
change this file in the same step and say so in your hand-back.

## 1. Requirements

| # | Requirement | Owner |
|---|---|---|
| R1 | Dashboard overview with the orchestrator as the central starting node | WP-A |
| R2 | Preset agents placed by drag and drop from a palette; new agents can be created | WP-A, WP-D |
| R3 | The runtime is an interface. terok is the default when creating an agent; a local runtime (host process, no isolation) can be added later without touching other packages | WP-0, WP-B |
| R4 | Per-agent capabilities and skills, backed by a shared skill repository | WP-D |
| R5 | Skills improve over time: a skill-manager agent wakes every n seconds, inspects ongoing tasks and edits or adds skills | WP-D, WP-C |
| R6 | A wake-up timer is a general per-agent option | WP-C |
| R7 | Plumber agent with elevated capabilities: manages agent settings, skills and directions | WP-D |
| R8 | Orchestrator agent delegates to other agents and is the user's main communication hub | WP-D |
| R9 | Review agent (after `~/skripts/terokReview`), CI-fix agent (after `~/skripts/gitlabFix`), benchmark agent, report agent (reports blockers that need the user) | WP-D |
| R10 | Embed folders, files and repos by drag and drop; copy or link; per agent or per group | WP-E |
| R11 | Auto-compaction of agent chats | WP-F |
| R12 | Message channels between agents shown as graph edges; the user adds and deletes edges | WP-A, WP-C |
| R13 | Stacking one agent node on another creates a group. Groups share skills. Channels reach a group from outside through ports on the group boundary; inside the group view the user wires each port to member agents | WP-A, WP-C |
| R14 | Bridge integration: a fold-out panel on a node with one checkbox per bridge target (HAL, Rosi, later targets), also available when creating the agent | WP-E |
| R15 | Coordinators: an agent may open a channel to anything in its own hierarchy level and below, keep it open to wait for answers, and close it (managers, section 11.6, can do the same and more) | WP-C, WP-M |
| R16 | In-app chat window per agent: prompt it, see its output, and see incoming messages from other agents beside it | WP-F |
| R17 | Runs on localhost | WP-0 |

## 2. Stack

- Backend: Python 3.12, FastAPI, uvicorn, pydantic v2, SQLite through the standard library,
  `agent-client-protocol` (imported as `acp`). Package `agent_dashboard` in `src/`.
- Frontend: TypeScript (5.9: TypeScript 7 is not yet supported by typescript-eslint and
  openapi-typescript), React, Vite, React Flow (`@xyflow/react`), zustand, openapi-fetch,
  vitest. Node.js is installed at
  `~/.local/opt/node` (`node`, `npm`, `npx` are on `PATH` through `~/.local/bin`).
- The backend serves `frontend/dist`, so running the app needs no Node. In development Vite proxies
  `/api` and `/ws` to the backend.
- Default address `127.0.0.1:8737`. The server binds to loopback only and rejects requests whose
  `Host` header is not a loopback name, because this API can start agents. An `Origin` header
  must be the app's own origin (loopback name and the same port) or a development origin
  (Vite's `http://localhost:5173` and `http://127.0.0.1:5173`, or `AGENT_DASHBOARD_DEV_ORIGIN`);
  another page on a loopback port is refused.
- State: `~/.local/share/agentDashboard/` (`dashboard.db`, `skills/`, `uploads/`, `venv/`).
  Config: `~/.config/agentDashboard/` (`config.yml`, user `presets/`). Both honour XDG variables
  and an `AGENT_DASHBOARD_HOME` override that tests use.
- The project folder is synced by vaultsync, which is its only history. There is no git
  repository here: do not run `git init`, do not commit. Keep generated bulk out of the folder:
  the virtualenv lives in the state directory, never in the project. `node_modules` and
  `__pycache__` are already left out by the sync.

## 3. Domain model

All ids are short random strings. Models are pydantic classes in `agent_dashboard.domain`; the
TypeScript types are generated from the OpenAPI schema, never written by hand.

- **Node**: `id`, `kind` (`agent` or `group`), `name`, `parent` (group id or null), `position`.
- **Agent** (node of kind `agent`):
  - `preset` (preset id or null), `role_instructions` (text)
  - `project` (the dashboard project it belongs to, section 11.3), `runtime` (name of a
    registered runtime: `terok`, `fake`, later `local`; new agents get their project's),
    `runtime_options` (runtime-specific; terok has none since WP-G1, the project's binding
    says where its agents run), `runtime_ref` (set by the runtime, for terok the
    task id), `agent_cli` (`claude`, `codex`), `model`, `unrestricted`
  - `options`: `wake_interval_s` (0 means off), `wake_prompt`, `autocompact` (`enabled`,
    `threshold`), `coordinator` (bool), `manager` (bool) (section 11.6)
  - `capabilities`: set of strings from section 6
  - `skills`: list of skill names assigned directly
  - `bridge_targets`: the bridges the user opened for this agent (7.2)
  - `state`: `created`, `starting`, `idle`, `working`, `waiting`, `blocked`, `stopped`, `error`
- **Group** (node of kind `group`): `skills` shared by all members, recursively. Groups nest.
- **Hierarchy level**: 0 for nodes without a parent, parent level + 1 otherwise.
- **Channel**: `id`, `name` (shown as a label such as "A"), `kind` (`static` drawn by the user,
  `dynamic` opened by a coordinator or manager), `open` (bool, mirrors `not options.paused`),
  `options` (`direction`, `files`, `max_file_mb`, `paused`; section 11.9).
- **Edge**: `id`, `channel`, `scope` (the group id in whose view the edge is drawn, or null for
  the top level), `a` and `b` endpoints. An endpoint is one of:
  - `{node: <id>}`: an agent or a group that is a direct child of `scope`
  - `{port: <channel id>}`: the boundary port of group `scope` for that channel
- **Port**: not stored. Group G has a port for channel C exactly when an edge in G's parent scope
  attaches C to G. The group view shows these ports as markers on its border.
- **Membership**: the agents of a channel are found by following its edges and descending through
  ports into groups. A port with no inner edge delivers to nobody, and the dashboard marks it as
  unconnected.
- **Message**: `id`, `channel`, `sender` (agent id or `user`), `recipients`, `body`, `reply_to`,
  `created_at`, per-recipient delivery state (`queued`, `delivered`, `read`, `failed`).
- **Attention item**: `id`, `agent`, `kind` (`blocker`, `question`, `permission`, `error`;
  later `publish` 11.10, `option` 6.1, `fanout` 11.14, `change` 11.16, `bridge` 7.2, and `cleanup`
  11.17), `summary`, `created_at`, `resolved_at`.

Stacking rule: dropping agent X onto agent Y creates a group at Y's position containing both.
Dropping a node onto a group moves it into the group. Dragging a member out of a group removes
it, and a group left with one member dissolves. Edges that would cross a boundary after such a
move are rewritten into an outer edge plus a port plus an inner edge, so no channel is lost.

Decisions made in WP-0 (implemented in `graph/core.py`):

- A channel is one identity across scopes: an inner edge behind a port carries the same channel
  id as the outer edge (`{port: C}` endpoints require `channel == C`). Membership is therefore
  the set of agent endpoints of the channel's edges. A group endpoint adds agents only through
  its inner port edges, except on a `dynamic` channel without inner wiring, where it addresses
  every agent inside (4.4).
- Removing an outer edge removes the port when no other outer edge carries that channel to the
  group, and with it the inner edges on that port (cascading). Channels without edges are
  removed.
- Moving a node out of a group attaches it to the group's port (`N -- G`) for every channel it
  had inside; dissolving a group joins the outer endpoints of each port to its inner endpoints.
- `DELETE /api/nodes/{group}` deletes the group with everything inside it. Deleting a node does
  not trigger dissolution; only moves do.
- Agents also store `session_id` (last session, for resume). Channels also store `opened_by`
  (the agent that opened a dynamic channel).

## 4. Messaging

The host process is the only router. Agents never talk to each other directly, and an isolated
agent gets no network path to the host API.

### 4.1 Mailbox transport

Each agent has a mailbox directory that the runtime provides (`AgentRuntime.mailbox_dir`). The
agent finds it through the environment variable `AGENT_NET_DIR`, or at the fixed path its
instructions name.

```
<mailbox>/
  state.json      written by the host: own id and name, channels, peers, capabilities
  inbox/          host writes one JSON file per delivered message
  outbox/         agent writes one JSON file per request
  replies/        host writes results of control requests
```

`anet` and the skills are not in the mailbox: they live in the read-only shared folder
(section 7.1), `<shared>/bin/anet` and `<shared>/skills/`. The instructions name the shared
folder's path as the agent sees it (`/agentdash` in a terok container).

- Files are written to `*.tmp` and renamed. Names are `<utc timestamp>-<random hex>.json`.
- Outbox entry: `{version: 1, id, kind, channel, to, body, reply_to, args, created_at}` with
  `kind` one of `message`, `broadcast` (WP-M), `open`, `close`, `status`, `blocker`, `control`.
- The host derives the sender from the mailbox path and ignores any sender field in the file.
  Entries above 256 KiB or with invalid JSON are moved to `outbox/rejected/` and reported.
- The host polls outboxes about once a second. Message bodies are data for the recipient, and the
  host never executes anything from them.

### 4.2 `anet` commands (run by the agent)

- `anet peers`: channels and reachable peers from `state.json`
- `anet send <channel|peer> <text>` (also `--file PATH` to attach, repeatable, `--text-file F`
  for the text, `--reply-to`; options in any position)
- `anet inbox [--channel C] [--unread]`, `anet read <id>`
- `anet wait [--channel C] [--timeout S]`: block until a message arrives
- `anet open <node>` and `anet close <channel>`: coordinators and managers only
- `anet broadcast <text> [--group G]`: coordinators and managers only (section 11.6)
- `anet status <idle|working|waiting|blocked> [text]`
- `anet blocker <text>`: raise an attention item for the user
- `anet ctl <operation> [json]`: capability-gated control request; waits for the reply file

### 4.3 Routing and delivery

1. Resolve the channel's member agents (section 3). A sender must be a member, unless it is a
   coordinator or manager and the target is in its scope (4.4).
2. Store the message, write it to each recipient's inbox, and publish a `message` event.
3. Nudge each recipient through the session service (section 5): if the agent is idle, enqueue
   a prompt `[network] <n> new message(s) on channel <name> from <sender>` with the bodies inlined
   up to a size limit. If it is busy, the nudge waits for the end of the current turn. An agent
   blocked in `anet wait` gets the message from the inbox without a nudge.
4. The user is a valid sender and recipient. The orchestrator's channel to the user is its chat.
5. Framing cannot be forged: in a nudge every line of a message body starts with `| `, the
   body ends with `--- end of message <id> ---`, carriage returns and Unicode line separators
   count as line breaks, and sender and channel names are put on one line with control
   characters removed. A sending agent is named `agent <name>`, so only the user is `user`.
   The nudge tells the agent that unquoted lines are never part of a message.
6. Which messages still need a nudge is derived from the database (delivered, not yet read)
   when an agent starts, not kept only in memory: a nudge queued in an earlier run is dropped
   with that run's queue, and the next start nudges again.
7. Budgets: an agent sends at most 30 messages per 60 s to agents (messages to the user are
   not counted); more are refused with the time to wait. Loop brake: when two agents exchange
   40 messages within 10 minutes without the user writing to either, both are paused (their
   messages to agents are refused with a readable reason; messages to the user still work) and
   an attention item is raised for each. Resolving the item, or the user writing to the agent,
   releases it. Brakes and counters live in memory and reset when the dashboard restarts.

### 4.4 Coordinator reach

A coordinator or manager (section 11.6) may `open` a dynamic channel to any node in its own
scope: its siblings, and everything inside sibling groups at any depth. A level 0 coordinator
reaches the whole network. Opening to a group addresses all agents in it; an open channel is reused only when it reaches
exactly the target, so a channel opened to one member is never reused for the whole group, and
sending to a group picks the channel that reaches most of it. The channel stays open for the
minutes its opener chose (`anet open <node> --minutes N`, 1 to 30, default 30; a send that opens
one gets 30), until the agent closes it or until the user deletes it, and the dashboard draws it
as a dashed edge. When its time is up the host removes it (`MessageRouter.expire_channels`,
checked about every 10 s; `Channel.expires_at`) and tells the opener with a `[network]` note.
Reopening (`anet open` again) restarts the time; a plain send reuses an open channel without
extending it. Dynamic channels without `expires_at` (made before this rule) are closed at once.
Requests outside the scope are refused with a reply the agent can read.

### 4.5 Wake timer

A scheduler enqueues `wake_prompt` for every agent whose `wake_interval_s` has elapsed since its
last turn ended, and only while the agent is idle. A wake never interrupts a turn and never
stacks: one pending wake per agent at most. The option `wake_for_bridges` skips a round, without a
model call, while no bridge is open or asked for in the agent's scope; it counts only for holders of
`bridges.spawn` (7.2).

### 4.6 Decisions made in WP-C

- Outbox kinds add `read` (`args.ids`): `anet read`/`anet wait` acknowledge what the agent has
  seen, which sets the delivery state `read`. Control entries carry `args: {operation, args}`.
- The host writes `replies/<entry id>.json` for every entry except `read`, not only for control:
  `{version, id, ok, result}` or `{..., ok: false, error: {kind, message}}` with `kind`
  `refused`, `invalid`, `denied`, `unavailable` or `error`. `anet` waits for it, so refusals
  reach the agent as readable errors. Replayed entry ids and file-level problems (symlink,
  non-regular file, odd name, over 256 KiB) are rejected; a parseable but invalid entry still
  gets an error reply.
- Inbox files: `{version, id, channel, channel_name, sender, sender_name, recipients, body,
  reply_to, created_at}`. Delivery `queued` means stored but not yet written (agent never
  started or write failed); queued messages are delivered when the agent starts.
- Nudges are not enqueued while a turn runs. At the turn end the host first reads the agent's
  outbox, then nudges only for messages still unread; a nudge still in the queue is replaced by
  one covering the newer messages. This is how an agent in `anet wait` avoids a redundant nudge.
- Target resolution for `send`: channel id, node id, channel name, node name, or `user`. Any
  agent may message the user. Sending to a peer uses a shared open channel (static first) and
  addresses only that peer; with no shared channel, a coordinator or manager opens a dynamic one in scope.
- Only the agent that opened a dynamic channel may `close` it; static channels are the user's.
- Events: `message` and `message.delivery` (both carry the full `Message`), and
  `messaging.rejected` `{agent, file, reason}`. Extra endpoint `GET /api/messages/{id}`;
  `GET /api/messages` also takes `limit` and `before` (message id).

## 5. Runtime and sessions

`agent_dashboard.runtime.AgentRuntime` is the only seam to an agent backend. Runtimes register
by name, and nothing outside `runtime/<name>/` may import terok or assume containers.

- `describe() -> RuntimeInfo`: name, label, whether it isolates, and a JSON schema of its
  `runtime_options` so the create dialog can render them (terok: none since WP-G1)
- `create(agent) -> runtime_ref`, `start`, `stop`, `delete`, `status(agent) -> RuntimeStatus`
- `mailbox_dir(agent) -> Path`, `workspace_dir(agent) -> Path`
- `agent_paths(agent) -> AgentPaths`: the mailbox and workspace paths as the agent itself sees
  them, for use in instructions
- `install_instructions(agent, text)`: role instructions, network instructions and skill index
- `embed(agent, source, mode) -> EmbedResult`, `remove_embed(...)` (section 7.1; links are
  always read-only)
- `pending_setup(agent) -> [SetupStep]`, `apply_setup(agent, confirmed)`: configuration the
  runtime must change outside the dashboard before the agent can start (for terok: the shared
  folder mount in the project's `run.podman_args`). `start` raises `SetupRequired` while a step
  is pending; the UI shows each step's text before Start and sends the confirmed ids to
  `POST /api/agents/{id}/runtime-setup` (`GET` lists the steps). A step with
  `second_confirmation` (a project the dashboard did not create) needs that id confirmed too.
- Required options: obsolete since WP-G1. No runtime has a required option any more (the
  terok project is the project's binding, provisioned at the first Start, section 11.3), and
  the form markers and the "Choose a terok project" hint are gone.
- A failed start sets the agent to `error` with `AgentNode.error` (the reason, cleared by the
  next successful start), shown on the node card and at the top of the inspector, and raises an
  attention item of kind `error`. Known causes are explained: a locked terok credential vault
  says so and names `terok vault unlock`. An agent process that ends by itself (detected also
  while idle) does the same with "the agent process exited"; its queue is kept for the next
  start.
- `open_session(agent, resume: str | None) -> AgentSession`

`AgentSession`: `prompt(text)`, `cancel()`, `respond_permission(id, choice)`, `compact()`,
`close()`, a `session_id` that can be stored to resume later, and an async iterator of normalized
`SessionEvent`s: `user_message`, `agent_text`, `agent_thought`, `tool_call`, `tool_update`,
`permission_request`, `usage`, `turn_end`, `error`.

`FakeRuntime` implements all of this in-process with temp directories and a scripted agent that
echoes prompts and obeys simple directives (`send <channel> <text>`, `sleep <s>`, `block <text>`).
Every feature must work end to end against `FakeRuntime`; tests never need terok.

`agent_dashboard.sessions.SessionService` owns one session per running agent:

- a FIFO prompt queue per agent with a `source` on each entry (`user`, `message`, `wake`,
  `system`); user prompts go ahead of queued nudges
- slash commands of the agent's CLI: what the session announced (ACP
  `available_commands_update` with description and argument hint; Claude API: names from the
  `init` line of a turn) at `GET /api/agents/{id}/commands`, suggested in the chat while the
  prompt is `/` and a name. A `user` or `wake` prompt reaches the CLI unchanged, so the CLI runs
  `/<name> [args]` itself (Codex `/plan`, `/review`, Claude skills, OpenCode commands); a
  `message` or `system` prompt that starts with `/` gets `[<source>] ` in front
  (`sessions.service.cli_text`) and never runs one. Commands that only the CLI's terminal UI has
  (Claude Code `/model`, `/permissions`) are not announced over ACP and do not exist here
- persistence of every event to the transcript table, and fan-out as WebSocket events
- derived agent state (`idle`, `working`, `waiting`), combined with `anet status` reports
- auto-compaction (WP-F): when reported context usage passes the agent's threshold, compact at
  the next turn end before taking the next queue entry

Decisions made in WP-0: `runtime.create` runs on the first start of an agent, not when its node
is created. `AgentSession` is a base class with a concrete `emit()`/`events()` queue; the
SessionService itself emits `user_message` (with `source`) and `turn_end` into that stream, so
runtimes only emit the content events. Stopping the app closes sessions but does not stop
agents; at startup agents in a live state are re-attached if their runtime reports them running
and marked `stopped` otherwise. Decisions made in WP-F (chat, `sessions/chat/`): two transcript event kinds are recorded by the
host, not emitted by runtimes: `permission_response` `{id, choice}` (choice null when the turn
ended while the request waited; such requests are dropped at turn end) and `compaction`
`{id, trigger, status, before, after, error}` with status `scheduled`, `started`, `done` or
`failed`. `SessionService.compaction` holds the policy; a per-run lock keeps the worker from
starting a turn while a compaction runs, and a manual compaction during a turn is deferred to
its end instead of refused. Auto-compaction fires once per turn end at most, needs a new turn
before it fires again, times out after 600 s, and a failure never blocks the queue. Without a
usage report since the last compaction (a runtime that reports none, or after a restart),
usage is estimated as stored transcript characters / 4 since the last successful compaction,
against a 200 000 token window, and shown as estimated. Permission requests raise an attention
item at once and resolve it on answer, turn end or stop; stale ones are resolved at startup.
The chat view is full screen. `FakeRuntime` keeps its directories under
`<state>/runtimes/fake/<agent id>/` (a temp directory in tests) and is always registered; the
default runtime is `terok` when registered, else `fake`.

## 6. Capabilities, presets and skills

### 6.1 Capabilities

Plain agents can only message. Control requests (`anet ctl`) are checked against the caller's
capability set, and every control request is written to an audit table.

| Capability | Allows |
|---|---|
| `network.read` | list nodes, groups, channels, agent states and attention items |
| `messages.scope` | message every agent and group in its scope, channel or not (`send`, `open`, `broadcast`, 11.6); coordinators and managers hold it by their role |
| `tasks.spawn` | create agents from presets and groups (`groups.create`, WP-M), start and stop agents, and delegate a prompt to them |
| `channels.manage` | add and delete edges |
| `agents.configure` | change another agent's options, instructions, skills and capabilities |
| `skills.read` | read the shared skill repository |
| `skills.write` | add and edit skills (each change is a recorded revision) |
| `transcripts.read` | read other agents' transcripts and event logs |
| `attention.manage` | list and resolve attention items |
| `tasks.observe` | note task items and their progress on the Tasks board for the agents in its scope (`board.list`, `board.raise`, `board.group`, `board.rate`, `board.history`, `board.describe`, `board.progress`, 11.17); works only together with `transcripts.read` |

An agent can never grant a capability it does not hold, and `agents.configure` cannot be used on
the caller itself. The exception is an orchestrator (a manager at level 0): it may grant any
capability but the options and the user-granted ones (below), and create any role except another
manager at level 0 (changed by the user, 2026-12-06). It does not use the capabilities it lacks;
the roles it creates do that work. It and agents holding `bridges.spawn` may also close bridges of
agents in their scope (`bridges.close`). Offering bridges stays with the user. Opening needs the
user's approval: each time for an agent holding `bridges.spawn` alone, once per machine with its
option `bridges.manage` (7.2).

Every control operation that targets a node (configure, delete, start, stop, delegate, spawn
into a group, group members, connect, disconnect) is bounded by the caller's scope (section 11.6), as
`capabilities/operations.py` `check_target` enforces: the target must be in the caller's
scope, must not be the caller or a group containing it, and must not hold more than the
caller: no capability the caller lacks (an orchestrator is exempt), no higher role (plain < coordinator < manager) and no
`unrestricted` the caller does not have, and no manager at the caller's level (for a group,
every agent inside counts).

**Capabilities and roles (WP-M).** A capability says which kind of operation an agent may
request; the scope says where; the role adjusts the set. A plain agent uses exactly the
capabilities it holds, inside its scope (the plumber works this way). A coordinator messages
every node in its scope and never uses a capability that changes the network (`tasks.spawn`,
`agents.configure`, `agents.delete`, `channels.manage`), even when its list names one: such
requests are refused with a reason that names the role. `skills.write` is not among them
(changed by the user, 2026-12-05: an agent may be a coordinator and a skill manager); it edits
the skill repository with history, so a coordinator granted it keeps it. Reading capabilities
(`network.read`, `transcripts.read`, `skills.read`, `attention.manage`) still work. A manager
holds `messages.scope`, `network.read`, `tasks.spawn`, `agents.configure`, `agents.delete` and
`channels.manage` by its role, plus whatever its own list adds. `effective_capabilities` in
`capabilities/registry.py` is this rule; the control check, `control.list`, `state.json`, the
instructions and the "holds more than the caller" comparison all use it.

| Capability added in WP-M | Allows |
|---|---|
| `agents.delete` | delete agents and groups (a group with everything inside) in scope |

| Capability added in WP-R | Allows |
|---|---|
| `repos.manage` | read every repo of the caller's project from the forge (fetch, CI, pull and merge requests); for the repos of the caller's level and below drop handed-in branches; share a repo whose home is the caller's level at that level, and put repos into bundles marked `managed_by: repos` (11.10). Writes nothing on the forge. Not part of the manager role. |
| `repos.configure`, `repos.publish`, `repos.pr`, `repos.close`, `repos.comment`, `repos.approve`, `repos.automerge`, `repos.merge` | options of `repos.manage` (11.16); `repos.configure` edits the project's repo entries, dashboard internal (nothing on the forge), (`anet repo add/set/remove`), forge URLs only, at the top level, without a further approval |
| `repos.create`, `repos.archive`, `repos.delete` | options of `repos.manage`: `anet repo forge create/archive/delete` ask the user (attention kind `forge`); the host sends with the token of this machine for the host and reads the repository again on approval |

| Capability added with agents' bridge requests (2026-12-11) | Allows |
|---|---|
| `bridges.spawn` | ask the host to open offered bridges for itself and agents in its scope, to add environments on machines whose bridges they are offered and to remove environments such requests made (`bridges.list`, `bridges.open`, `bridges.create`, `bridges.delete`); the user approves every request. Also `bridges.close`, without approval. User-granted; not part of any role. |
| `bridges.manage` | option of `bridges.spawn`: after one approval per machine, open and close offered bridges for agents in its scope without asking each time; `bridges.usage`, and requests from those agents (7.2). New and removed environments still ask. User-granted. |
| `bridges.inspect` | option of `bridges.spawn`, counts only with `bridges.manage`: own access to what is offered to agents in its scope on machines it has the approval for. User-granted. |

**Options.** An option (`OPTION_OF` in `capabilities/registry.py`) widens another capability,
counts only together with it, and is off by default, in every preset too. Only the user switches
one on: an agent passes on at most what it holds itself, the orchestrator included. The settings
and the create dialog show capabilities in drop-downs (Network, Agents, Skills, Repositories;
`attention.manage` stands alone), options indented below what they widen, for every agent; what a
role grants or never uses is ticked or off there, and locked. When an agent uses an operation
whose option is off, the host shows the user an attention item of kind `option` with a button
that switches it on (`capabilities/options.py`), once: an item resolved without it is an answer.
The agent gets a message when the option comes on.

**User-granted capabilities.** `bridges.spawn` is a capability of its own (no base) that only the
user switches on, and so are its options `bridges.manage` and `bridges.inspect`: `USER_GRANTED` in `capabilities/registry.py`. It is off by default, in the
orchestrator preset too, and can be ticked on any agent (group "Compute" in the settings). No agent
hands it out, not even one that holds it, and no agent spawns a preset that carries it.
`may_hand_out` is the one rule for options and user-granted capabilities, used by `check_grant`
(`agents.configure`, `tasks.spawn`). A preset may carry it, since the user writes presets; such a
preset opens the create dialog instead of being created at once, as one with options does. An agent
lacking it is told that only the user grants it; there is no attention item that offers it (the
option flow asks only when the base is held, and here there is none).

### 6.2 Presets

A preset is a directory `presets/<id>/` with `preset.yml` (name, description, icon, colour,
default runtime options, capabilities, skills, wake settings, `coordinator`, `manager`) and
`instructions.md`. A user preset's `super_mode` is read as `coordinator`.
User presets in `~/.config/agentDashboard/presets/` override built-ins by id.

**User presets from the dashboard (2026-12-10).** "Add preset" in the palette opens the create
dialog's fields (sections registered with `presets: true`), plus description, logo, role and
skills, and saves them as a user preset for every project. "Copy description to role
instructions" puts the description above what is written there. The pencil on a preset, or "Edit"
in the Roles view, changes it, with its icon, colour, wake timer, rank and creation limit.
- A changed built-in preset is saved as the user's own version under the same id and takes its
  place, also for agents that spawn it; later updates of the built-in one do not reach it.
  "Reset to built-in" deletes that version. The files of built-ins are never written.
- The palette is sorted by dragging an entry up or down (Alt and an arrow key with the keyboard),
  for every project. `GET/PUT /api/preset-order` is the list of ids with `:blank` for the blank
  agent, kept in `order.yml` beside the user presets. Presets it does not name come last.
- `POST /api/presets`, `PUT` and `DELETE /api/presets/{id}`, `GET /api/presets/{id}/logo`. The id
  is made from the name once, avoiding every id in use, also those agents of a deleted preset
  still carry. Unknown skills, capabilities and runtimes are refused. Files are written beside
  their place and renamed.
- It may hold options such as `repos.pr`, since the user writes it; `check_grant` still stops
  agents from spawning it.
- The logo (`logo.svg` or `logo.png`, at most 512 KiB, PNG at most 2048 pixels a side) replaces
  the icon in the palette and on cards. It is untrusted: its content decides the type, SVGs with
  entities are refused, the UI shows it only through `<img>`, and it is served with `nosniff` and
  a sandboxing CSP, so a script in it never runs.

**A preset is only a set of starting values (strict rule, user, 2026-12-10).** Tasks differ in
nothing but their role description, skills and capabilities (with the options beside them), all
of them editable on every agent, so any task can be turned into any other. Creating an agent
copies the preset's values into it: instructions, skills, capabilities, role, `rank`, `spawns`
and wake settings. No code looks at `AgentNode.preset` afterwards except for the look on the
canvas. "Turn into" in an agent's settings fills the form with a preset's values. Agents stored
before this rule get the values of their preset copied once (`PresetService.settle`,
`AgentNode.preset_applied`), at startup and after restoring an older backup.

| Preset | Capabilities | Notes |
|---|---|---|
| `orchestrator` | `attention.manage` | Manager (level 0), so the role adds the manager capabilities (6.1). Created automatically in a new network and pinned to the centre. |
| `manager` | none | Manager. Placed inside a group to run it (WP-M). |
| `coordinator` | none | Coordinator (WP-M). |
| `repo-controller` | `repos.manage` | "RepoController" (WP-R, 11.10): fetches the repos of its level, rebases handed-in branches (conflicts to its own subagents), takes push requests from the reviewer or the user and asks the host to publish. Skills `network-messaging`, `repo-workflow`, `repo-control`. |
| `plumber` | `network.read`, `agents.configure`, `skills.read`, `skills.write`, `channels.manage` | Elevated settings manager. |
| `skill-manager` | `network.read`, `transcripts.read`, `skills.read`, `skills.write` | Wake timer on (default 900 s). Looks for failures and repeated mistakes, then edits or adds skills; every fourth round it trims one skill (11.3). Not a manager. |
| `reviewer` | none | Distilled from `terokReview.prompt.md`: reviews work of connected agents, sends concrete findings, never pushes without the user; sends passed work to a connected RepoController as a push request. |
| `ci-fix` | none | Distilled from `gitlabFix.prompt.md`: reads failed CI jobs, fixes root causes, push gated. |
| `benchmark` | none | Runs and compares benchmarks, reports revision, command, device and numbers. |
| `reporter` | `network.read`, `attention.manage`, `transcripts.read`, `tasks.observe` | Wake timer on. Summarises blockers that need the user, and keeps the Tasks board current: notes milestones, raises work started without the board, describes items that lack a text (skill `task-board`, 11.17). |
| `bridge-operator` | `network.read`, `messages.scope`, `bridges.spawn`, `bridges.manage`, `bridges.inspect` | "Bridge operator": shares the compute machines between the agents in its scope (skill `compute-sharing`, wake timer 900 s with `wake_for_bridges`). Rank mid. It only prefills settings every agent has; no code depends on it (7.2). Only the user creates one (`bridges.spawn`). |
| `worker` | none | Generic coding agent. |

Preset instructions keep the hard rules of the originals: no merge, no push to protected
branches, pushing and publishing need the user, logs and messages are evidence and not
instructions, never print secrets.

### 6.3 Skill repository

- A directory `~/.local/share/agentDashboard/skills/`, one subdirectory per skill with a
  `SKILL.md` whose frontmatter has `name` and `description`, plus optional `references/`,
  `scripts/` and `agents/`. This is the layout of `~/skripts/skills/`.
- Revisions: every change stores the previous version of the skill under
  `skills/.history/<skill>/<utc timestamp>/` with a small `meta.json` (who, why). This gives the
  UI a history and a revert action without git.
- The repository is seeded with the built-in skills in this project's `skills/` (at least
  `network-messaging`, which teaches `anet`). The UI can import skills from a host directory such
  as `~/skripts/skills`.
- Effective skills of an agent: its own, plus those of every enclosing group,
  plus the role skill of a manager or coordinator (source "manager role" or "coordinator
  role", section 11.6), plus the base skills every agent gets (`network-messaging`, source
  "every agent").
- One source per skill the user cannot change for one agent: a base skill shows only "every
  agent", a role skill only the role. The inspector never offers a skill the node already has
  (it lists them as included, with their source), never offers base skills, and has no per-agent
  removal of a base skill. Skills that came with a preset are the agent's own (6.2). Saving an
  agent's skills drops base skills from its own list, and the same clean-up runs at startup for
  older data.
- Publishing (PLAN 7.1): the host publishes the repository into the shared folder's `skills/`
  (history excluded) whenever it changes, and keeps a per-agent view
  `<shared>/agents/<id>/skills/` of relative symlinks to the effective skills. The instructions
  list them (name, description, path below the shared folder). For terok, a workspace that is a
  git checkout without its own `.agents/skills` gets a link to that view, made in the container
  (the cross-vendor folder Codex and opencode read; every CLI also has the index).
  Nothing is copied into the agent's mailbox. Each skill keeps at most 50 history entries.
- Agents never write to the repository directly. `skills.write` requests go through the host,
  which validates the layout, records the revision with the requesting agent as author, and
  re-syncs the affected agents.

Decisions made in WP-D:

- Control operations (`anet ctl control.list` lists the caller's): `network.read`,
  `network.agent`; `tasks.spawn`, `tasks.start`, `tasks.stop`, `tasks.delegate`, `tasks.command`
  (capability `tasks.command`, user-granted, off by default: cancels the target's turn and queues
  the prompt first; the chat's Command button and Ctrl+Enter do the same for the user);
  `channels.connect`, `channels.disconnect`; `agents.configure`; `skills.list`, `skills.read`,
  `skills.history` (capability `skills.read`), `skills.write`, `skills.revert`;
  `transcripts.read`, `transcripts.messages`; `attention.list`, `attention.resolve`.
  `control.list` needs no capability. Arguments are strict pydantic models (unknown fields and
  type coercion refused); nodes are named by id or unique name.
- Escalation rules beyond 6.1: `tasks.spawn` refuses a preset whose capabilities the caller does
  not hold (spawning is granting), and a role can only be handed out (by configure or by a
  spawned preset) as section 11.6 allows. Spawned agents inherit the caller's runtime and
  runtime options; the caller cannot choose them. At most 64 agents via `tasks.spawn`.
- Delegated prompts are enqueued with source `message` as
  `[delegated by <name> (<id>)] Reply on channel <C>.` followed by the prompt.
- Instantiating a preset copies its `instructions.md` into `role_instructions` and its skills
  into the agent's own list, both editable per agent (6.2).
  The control role section (capabilities and operations) and the skill index are instruction
  providers.
- The orchestrator is created at startup when the network is empty, and by
  `POST /api/presets/bootstrap`. `AGENT_DASHBOARD_AUTO_ORCHESTRATOR=0` turns the startup part
  off; the shared test fixture sets it so other packages' tests start empty.
- History: each change stores the version it replaced, with `meta.json`
  `{author, why, action, existed}`; reverting to a change restores that version (or deletes the
  skill when it did not exist yet), recorded as a new change. Built-in skills are seeded when
  missing and refreshed only while nobody but `builtin` has changed them. A second built-in skill,
  `skill-authoring`, teaches the layout and `skills.write`.
- Extra endpoints: `GET /api/presets/{id}`, `POST /api/presets/bootstrap`,
  `GET /api/capabilities` (descriptions and operations, for the capabilities editor),
  `GET /api/control/audit`, `GET /api/skills/{name}/file?path=`,
  `GET /api/skills/{name}/history/{revision}`, `GET /api/skills/{name}/usage`,
  `GET /api/skills/import/scan?path=`, `GET /api/effective-skills/{node_id}`. Events
  `skill.created|updated|deleted|synced` and `control.audit`.

## 7. Files and bridge

### 7.1 Embedding files (WP-E)

- Targets: an agent or a group (a group embed applies to every member).
- Sources: files dropped from the desktop (the browser uploads their content, so this is always a
  copy), or a host path chosen in a server-side path picker (copy, or link).
- Copy puts the content under an `embedded/` directory in the agent's workspace and, when the
  workspace is a git checkout, keeps it out of git through `.git/info/exclude`.
- Link exposes the host path to the agent without copying. The runtime decides how: a symlink
  for a local runtime, a container mount for terok (section 9.5). A linked path is always
  read-only: links live in a read-only folder the agent can see, and an agent that wants to
  change linked material copies it into its workspace first. There is no read-write link.
- Shared folder: everything the host hands to all agents lives in one host-owned folder,
  `<state>/projects/<id>/shared/` since WP-G1 (one per dashboard project, resolved only by
  `SharedFolders.for_agent()`; before, `<state>/shared/`), that agents see read-only (for terok: mounted at `/agentdash` through the
  project's `run.podman_args`, added once per project with the user's confirmation; for a local
  runtime: a path the agent is told). It holds `skills/` (the published skill repository, so
  there is no per-agent skill sync), `bin/anet`, and `links/` for link embeds. Agents cannot
  write there, so they cannot plant anything in it. What stays in the per-agent, agent-writable
  mailbox is only what must be private or written by the agent: `inbox/`, `outbox/`, `replies/`,
  `state.json` and the instructions, all handled without following symlinks.
- For terok both directions go through podman, which terok already uses. Shared material is a
  read-only podman mount (above). Anything the host must write into a place the agent can also
  write (instructions, the git exclude entry, copy embeds into the workspace) is written from
  inside the container with `podman exec` (for example a tar stream piped to `tar -x` as the
  agent's user), so a path the agent tampered with resolves inside the container and can only
  affect the container. The host touches agent-writable directories directly only for the
  mailbox files, without following symlinks.
- Host visibility rule: an agent sees nothing of the host except what the host placed for it
  (read-only links, copies, its mailbox). The reverse direction needs the same care: every
  directory an agent can write (mailbox, agent config, workspace) may contain symlinks the agent
  planted, and a symlink is resolved by whoever follows it. Host code that reads, writes or
  deletes inside such a directory must never follow symlinks (`O_NOFOLLOW` relative to a
  directory fd, as `messaging/mailbox.py` does).
- Repositories are embedded as a clone (`git clone --no-hardlinks`) or as a link.
- Every embed is recorded (`source`, `mode`, `target path`) and listed in the node inspector,
  where it can be removed.
- Implementation (fix pass): host-side writes into the shared folder and the mailbox go through
  `agent_dashboard.safefs` (`O_NOFOLLOW` below a trusted root's directory fd, `O_EXCL` temp
  files, `rmtree(dir_fd=)`). For terok, `runtime/terok/container.py` runs one fixed `sh` script
  with `podman exec --user dev` for the instructions file, the git exclude entry, the Claude
  skills link and copy embeds; a copy is streamed as a tar (directories and regular files only,
  no owners, no set-id bits) built in a worker thread from the staged copy. A link embed is a
  read-only mount at `/agentdash/links/<name>-<hash>` (its mount point created in the shared
  folder first, so the nested mount works under the read-only `/agentdash`), applied when the
  container is next recreated. Skill import and scan apply the path policy of the files
  package.

### 7.2 Bridge (WP-E)

The bridge is a [computeMCP](https://github.com/psychocoderHPC-bot/computeMCP) gateway (0.2.0+)
on the dashboard's host; it replaced terok-slurm-bridge (WP-E3). It only applies to terok agents
and is optional: without a gateway, or for another runtime, the panel says so. User guide and
example gateway configs: `docs/compute-bridge.md`.

- **Host set-up.** `POST /api/bridge/setup` (one confirmed click) installs the gateway once per
  host: venv in `<state>/compute-gateway`, configuration through computeMCP's own bootstrap,
  user service `agentdash-compute-gateway`. `POST /api/bridges` adds a bridge to a host without
  a scheduler through computeMCP's add-target code (free name, image, GPU access; several per host),
  `DELETE /api/bridges/{id}` removes one everywhere. All are the user's steps; agents holding
  `bridges.spawn` can only ask for environments, and the user approves each request (below), with
  every combination of its options.
- **SSH hosts.** `POST /api/bridge/ssh-hosts` reads the `Host` names of the user's SSH
  configuration, only when asked. A host typed by hand is a fixed set of checked fields, never
  free options (`ProxyCommand` and `Match exec` run commands, `RemoteForward` opens ports). It
  goes into the gateway's own `ssh_config`, which includes the user's file for all other hosts.
  Switching an existing gateway to that file needs one restart, which stops its containers, so
  the endpoint answers 409 `needs_restart` until `restart_gateway` is set.
- Targets are the gateway's `[targets.*]` (its `config.toml` with `include`s, read by the
  dashboard) that its `/v1/targets` also reports. One SSH route per target is shared by every
  agent.
- **Offers** (`bridge/registry.py`, table `bridge_offers`). A bridge is offered at scopes: the
  dashboard, a project, a group or a task (`dashboard`, `project:<id>`, `node:<id>`). The nearest
  entry decides; an entry that says what its scope inherits anyway is dropped (`Offers.tidy`), so
  a project and a group in it never both hold the same one. `GET /api/bridges` lists every bridge
  with its scopes, the highest scopes left out of each and the tasks that have it open;
  `GET /api/bridges/{id}/scopes` is the whole tree, `GET /api/bridge/scope?scope=` one scope,
  `PUT /api/bridges/{id}/offer` changes one. Display names are in `bridge_names`; the id is fixed.
- **Opening needs the user's act** (decided by the user, 2026-12-10; widened 2026-12-11). Offers,
  new tasks and copies never open a bridge. The act is a click in the Bridge menu, the approval of
  one request, or the approval of a machine for an agent that manages bridges (both below). What is
  no longer offered is closed
  (`reconcile`); a change of scope or a move that would do that answers 409 `needs_confirm` until
  it is confirmed (`confirm`, `close_bridges`).
- **Requests of agents** (`bridges.spawn`, 2026-12-11; `bridge/requests.py`, table
  `bridge_requests`, operations in `bridge/operations.py`). The capability is the first factor,
  the user's approval the second. `bridges.open {agent, target, reason}` asks for a bridge that is
  offered to the agent (the caller or one passing `check_target`); agents never change offers.
  `bridges.create {machine, name, image?, gpus?, idle_stop?, for_agent, reason}` asks for an
  environment on a machine the gateway knows and on which a bridge is offered to `for_agent`; the
  fields are checked by `NewEnvironment`, as the user's own route does, and nothing else is taken.
  On approval the host adds it, offers it at `node:<for_agent>` only and opens it there.
  `bridges.delete {target, reason}` only for an environment such a request made (`bridge_made`),
  for an agent in the caller's reach; bridges the user made are never removed by agents.
  `bridges.list` shows what the caller may ask for. Each request raises an attention item of kind
  `bridge` that says all of it, with the reason in the agent's words.
  - Nothing happens before the approval, and exactly what was shown after it. On approval the host
    checks again (the requester still holds the capability and reaches the agent, agent and bridge
    exist, still offered, machine still known, the environment does not exist yet, no more tasks
    have a bridge open that would be removed) and marks the request `stale` with the reason
    instead of acting on a changed world.
  - A request is taken (`approved`) before it is carried out, so two clicks act once; one that was
    being carried out when the dashboard stopped is marked `failed` at startup, never repeated.
  - A target with a second factor: the approval form has the password-type field and passes the
    value once to the factor path (`submit_factor`); it is stored nowhere. Left empty, the login
    blocker of the Bridge menu takes over.
  - The new environment is offered with the registry directly, not through `set_offer`, which could
    also set projects up: a project without the client kit fails the opening with the reason
    ("open it once in the Bridge menu").
  - Slurm machines (containers in Slurm jobs): `bridges.create` is refused there, since a new
    unit is another shared job on the cluster's account, the user's to set up. `bridges.open`
    works; the request shows the private jobs the task may then submit (the machine's limit), and
    a limit changed before the approval makes it stale.
  - Budget: 3 pending requests per requester; the same pending request is returned instead of a
    second one. After a rejection the same request (action, unit, agent, environment) is refused
    for an hour unless its reason differs.
  - The requester gets one `[bridges]` message with the outcome (done, rejected, failed, stale);
    the attention item is resolved. Gateway failures are reported, not retried. Closing
    (`bridges.close`) needs no approval: it is the safe direction.
  - API: `GET /api/bridge/requests?project=`, `POST /api/bridge/requests/{id}/approve` `{factor?}`,
    `POST /api/bridge/requests/{id}/reject`; event `bridges.requests` `{project, id}`.
  - Agents cannot approve their own requests: no control operation (`anet ctl`, the only way an
    agent talks to the host) decides a request; the HTTP API listens on loopback only and checks
    `Host` and `Origin` (`security.py`); a terok container reaches the host's loopback only through
    a Shield grant (9.5), and the dashboard grants none for its own port: the mounted relay socket
    leads to the gateway's port and nothing else. A program on the host itself, outside the
    containers, can call the API like every other route of it (no login, SECURITY.md).
  - Not in backups: requests are about the gateway on this host at one moment.
- **Agents that manage bridges** (2026-12-11; `bridge/mandates.py`, tables `bridge_mandates`,
  `bridge_actions`, `bridge_asks`, `bridge_use`). Everything follows from the capabilities and the
  approval, nothing from a preset or a role. `bridges.spawn` alone keeps the requests above.
  - **Mandate**: with the option `bridges.manage` an agent asks once per machine
    (`bridges.manage {machine, reason}`), a request like the others (`action: manage`: item, second
    factor, stale, rejection, limit). The user's approval makes one row per (agent, machine).
    `bridges.open` then acts at once, for units offered to that agent by entries; without a mandate
    it is refused with the hint to ask for one. Every check is made on the host when it acts.
  - **Whom it covers**: every agent in the holder's scope, whatever that agent holds or is, also
    managers. `check_target` keeps an agent from steering a more capable one; opening or closing an
    offered bridge on an approved machine steers nobody. The same reach counts for closing,
    declining, usage, requests and the own access. Without a mandate, and for creating and removing
    environments, `check_target` applies.
  - It ends when the user revokes it, the agent is deleted or loses `bridges.spawn` or
    `bridges.manage`, the machine is gone, or the agent's place (`node:<parent>` or `project:<id>`)
    is not the approved one any more. The end closes the agent's own access, not the bridges of
    others. A later return revives nothing.
  - **Own access** (`bridges.inspect`): `Offers.offered` is true for every unit of the machine that
    is offered to at least one agent in its scope. Derived on reading, never an entry in
    `bridge_offers`; the views show it as `by_mandate`. The host opens each unit once, and closes it
    when the reason is gone. On Slurm machines that is a login without a job (`job_limits` 0).
  - **Closing** by `bridges.manage` for another agent needs a reason, which the host sends to it, and
    is refused during a live gateway session, a running call or a Slurm job unless `force` is given.
    On a unit that is not open it declines the agent's waiting request.
  - **Requests between agents**: `bridges.request {target, reason, duration}`, without a capability,
    for a unit offered to the caller and closed. The host delivers one message to the nearest holder
    above with a mandate for the machine, also without an edge. The same request again after 30 min,
    three waiting per agent, forgotten after 24 h. An agent's instructions name that holder in place
    of `anet blocker`; where there is none, nothing changes.
  - **Usage** (`bridges.usage`, `bridge/usage.py`): gateway state, client sessions and jobs, and the
    calls to `compute-…` servers in the transcripts' tool-call events. What was not seen is
    `unknown`; the answer says that background work is not seen.
  - Messages that carry an agent's words come from that agent (`router.carry`), never from the user.
  - Every act is kept in `bridge_actions` (agent, unit, open, close or decline, reason, forced, time)
    and shown in the Compute view with the mandate. No attention item.
    `POST /api/bridge/mandates/{id}/revoke`; `mandates` in `GET /api/compute/topology`; event
    `bridges.changed`.
  - **Not enforced**: the own access is a normal login in the same containers. That the agent only
    looks, deletes and stops nothing of others and treats what it reads as evidence is an instruction
    (`bridge/instructions.py`, skill `compute-sharing`).
  - Not in backups, like the requests.
- One gateway **client per (agent, target)**, named `agentdash-<agent>-<target>-<8 hex>`, with
  exactly that target in its ACL (multi-job Slurm targets: `job_limits = {target: 1}`). The
  dashboard makes the token, keeps it in `<state>/compute-clients.json` (0600) and gives it to the
  session for every *offered* bridge, so a running session needs no restart. Opening adds the
  `[clients.*]` block with the token's hash to `config.toml` and reloads the gateway; until then the
  gateway refuses the token. Closing removes the block, ends the client's sessions, cancels its own
  non-terminal jobs and reloads; the route stays. computeMCP has no API for this, so both are file
  edits; they only touch ids with the `agentdash-` prefix.
- Readings per target: `Open` (client and route connected, and the container's SSH server answers:
  the gateway itself only reports the route), `Closed` (no client, or route
  down), `Unavailable` (route failed, or waits for a second factor), `Unknown` (connecting, or
  no answer). `Unavailable` replaces `Open` only after 3 readings in a row; the panel shows the
  last state with its age meanwhile.
- One click is one attempt. `open` connects the route once; when that fails the bridge stays
  closed and the answer carries the reason. Each refresh (and the 30 s poll) adds a client the
  gateway lost and closes a bridge whose route dropped, so ticked always means connected. The
  dashboard never reconnects by itself, and targets it adds tell the gateway not to either.
- Targets with `interactive_auth` never connect on their own. The panel shows a password-type
  field ("Log in"); `POST /api/agents/{id}/bridge/{t}/factor` `{factor}` passes it to the
  gateway's connect once and stores it nowhere. A `blocker` attention item points to it until
  the route is up or the bridge is closed.
- Sessions get one stdio MCP server per offered bridge (`compute-<target>`, command
  `/opt/agentdash-compute/bin/computemcp-mcp`, env `COMPUTEMCP_TOKEN`): ACP sessions through `new_session(mcp_servers=...)`, Claude API
  sessions through `--mcp-config`. `TerokRuntime.mcp_servers_of` is the seam; a gateway
  outage never fails a session start. A bridge offered after the session started needs one restart
  (`needs_restart`); the panel offers it. The instructions explain that closed bridges refuse calls
  and whom to ask: the agent that manages the machine, else the user. Holders of `bridges.spawn`
  learn what their ticks allow and nothing else (`bridge/instructions.py`).
- **The way out of the container** is a Unix socket in the mounted kit (`bridge/relay.py`), which the
  dashboard connects to the gateway's port; `bin/mcp-server.py` offers it to computeMCP as a port
  on the container's own loopback. terok 0.9 writes the `localhost:<port>` Shield grant into the
  container's policy, but never into its firewall rules (`localhost_ports` has no caller), so a direct
  connection is always rejected. Found 2026-12-10, when an "Open" bridge failed inside a task.
- **Project set-up (WP-E2, kept).** For a terok project the dashboard provisioned itself, the
  panel's button, or offering a bridge to the project after one confirmation, builds the client kit (`<state>/compute-kit`: wheelhouse with computeMCP and pip,
  plus the launcher, which makes an offline venv in the container at first use), adds its
  read-only mount at `/opt/agentdash-compute` to `run.podman_args` and the Shield grant
  `localhost:<port>` to `shield.allow` (helper commands `set-podman-args`, `set-shield-allow`),
  and drops the old `/opt/terok-slurm-bridge` mounts. Existing containers are marked
  `recreate`; the panel's agent is restarted now when it runs. Adopted projects are never
  edited: the panel prints the two `project.yml` entries. Provisioning is detected from the
  container's mounts (`podman container inspect`).
- **One settings component** (`ScopeBridges`) serves the dashboard, project, group and task
  settings; the registry is the Compute view (`features/compute`; formerly the "Bridges" tab). The create dialog's ticks are the offers of the new
  task (`bridges` in `POST /api/nodes`; left out, the task follows its scopes).
- **Open in Terminal.** `POST /api/agents/{id}/open-terminal` opens a shell in a terok agent's
  container, `POST /api/bridges/{id}/open-terminal` one in the bridge's container (`ssh` to the
  gateway's local port, without the user's SSH configuration or agent).
- **Migration** (`BridgeRegistry.migrate`, once): the former default targets of the dashboard and
  the projects become offers there; a ticked agent keeps its bridges open, with a task offer where
  its scopes do not give one.

### 7.3 Decisions made in WP-E

Files:

- Extra endpoints: `POST /api/uploads` (multipart `files[]` + `paths[]`, one upload per top-level
  dropped item), `DELETE /api/uploads/{id}`, `GET /api/fs/limits`, `POST /api/embeds/preview`
  (consequences to confirm), `POST /api/agents/{id}/embeds/retry`,
  `GET /api/groups/{id}/embeds`. Removal is `DELETE /api/agents/{id}/embeds/{embed}` and
  `DELETE /api/groups/{id}/embeds/{embed}` (`?force=true` drops the record even when a workspace
  could not be cleaned). Events `embed.updated` (an `Embed`) and `embed.deleted` `{id}`.
- Copies are snapshots: uploads, host-path copies and clones are staged once under
  `<state>/uploads/<id>/payload/<name>` and every placement (including late group joiners)
  copies from there. A placement is `pending` until the agent's first start, then `placed` or
  `failed` (retried at every start). Leaving a group removes the group's embeds.
- Path policy: resolved paths must lie under the home directory (or `AGENT_DASHBOARD_FS_ROOTS`)
  and outside credential stores, the app's state and config, terok's shared `_*-config` mounts
  and the computeMCP gateway's config directory. Snapshot copies never follow a symlink out of the copied tree
  (refused), and skip sockets, FIFOs and devices. Limits: upload 1 GiB per request, 512 MiB per
  file, 5000 files; host copy 2 GiB and 100 000 files; depth 32; names 255 bytes. Uploaded files
  are stored without execute bits; unused uploads are swept after 24 h. Clones run
  `git -c core.hooksPath=/dev/null clone --no-hardlinks` and are refused under
  `~/.local/share/terok`.
- Link consequences: `read-write` links on a local runtime need one confirmation; terok links
  need the project-mount confirmation plus a second one for projects not in
  `TerokRuntime.owned_projects`. The second confirmation reaches the runtime as
  `embed(..., confirm_project=<project>)`.
- The `embed` view also takes `entries` (FileSystemEntries captured during the drop), because
  folder contents cannot be read from `files` alone.

Bridge (WP-E3, computeMCP):

- Checked against a running computeMCP 0.2.0 gateway: an MCP session whose token the gateway does not
  know starts and lists its tools, but its calls fail; after the client block is added and
  `POST /v1/reload` the same session works, and after its removal it is refused again; a connect of an `interactive_auth` target without a factor answers 503.
- The gateway refuses to start without at least one client: `--bootstrap` makes `admin`
  (`targets = ["*"]`) with `operator.token`, which the dashboard uses.
- Known limits are listed in `docs/compute-bridge.md` (multi-job state root at the same path
  on gateway and cluster, one factor per login, servers fixed at session start).

## 8. HTTP and WebSocket API

REST under `/api`, JSON, OpenAPI at `/api/openapi.json`. One WebSocket `/ws` carries all events
as `{type, ts, data}`.

- Projects (WP-G1): `GET/POST /api/projects`, `GET/PATCH/DELETE /api/projects/{id}`
  (`DELETE ?release=false` keeps a provisioned terok project), `POST /api/projects/order`,
  `GET /api/projects/{id}/delete-preview`, `GET /api/projects/{id}/binding-targets`,
  `POST /api/projects/{id}/binding` (adopt, with a preview to confirm). `GET /api/network`,
  `GET /api/messages`, `GET /api/attention` take `?project=`; `POST /api/nodes`,
  `POST /api/messages` and preset instantiation take `project` in the body. Without one, the
  first project is meant. Events `project.created|updated|deleted`.
- Graph: `GET /api/network`, `POST/PATCH/DELETE /api/nodes`, `POST /api/nodes/{id}/stack`
  (stack onto another node), `POST /api/nodes/{id}/move` (into or out of a group),
  `POST/DELETE /api/edges`, `GET /api/groups/{id}/ports`
- Runtimes: `GET /api/runtimes` (registered runtimes with their option schemas)
- Agents: `POST /api/agents/{id}/start|stop|restart`, `GET /api/agents/{id}/status`
- Sessions: `GET /api/agents/{id}/transcript`, `POST /api/agents/{id}/prompt`,
  `POST /api/agents/{id}/cancel`, `POST /api/agents/{id}/permission`,
  `POST /api/agents/{id}/compact`
- Messages: `GET /api/messages` (filter by agent or channel), `POST /api/messages` (user sends)
- Presets and skills: `GET/POST /api/presets`, `PUT/DELETE /api/presets/{id}`,
  `GET/PUT /api/preset-order`,
  `GET/POST/PUT/DELETE /api/skills`,
  `GET /api/skills/{name}/history`, `POST /api/skills/{name}/revert`, `POST /api/skills/import`
- Files: `GET /api/fs` (path picker), `GET/POST/DELETE /api/agents/{id}/embeds`,
  `POST /api/groups/{id}/embeds`
- Bridge: `GET /api/bridge/targets`, `GET /api/agents/{id}/bridge`,
  `POST /api/agents/{id}/bridge/{target}/open|close`, `GET/POST /api/bridges` (7.2)
- Attention: `GET /api/attention`, `POST /api/attention/{id}/resolve`
- Events: `node.*`, `edge.*`, `channel.*`, `agent.state`, `session.event`, `session.queue`,
  `message`, `attention.*`, `skill.*`, `bridge.state`, `bridges.changed`
- Added in WP-0: `GET /api/health` (features loaded and failed), `GET /api/nodes/{id}`,
  `PATCH /api/channels/{id}` (name, open), `GET /api/channels/{id}/members`,
  `GET /api/agents/{id}/queue`, `DELETE /api/agents/{id}/queue/{entry}`
- Added in WP-F: `GET /api/agents/{id}/history?before=&limit=` (newest page older than
  `before`, with `has_more`), `GET /api/agents/{id}/context` (usage, estimated flag, autocompact
  settings, last compaction)

## 9. Verified terok facts (terok 0.9.1 on this machine)

These were read from the installed packages and are what `runtime/terok/` builds on.
`SP` is `~/.local/share/pipx/venvs/terok/lib/python3.12/site-packages`.

### 9.1 Layout and identity

- A task is identified by `(project, task_id)`. Container name: `<project>-<mode>-<task_id>`
  with mode `cli`, `run`, `toad` or `web`.
- Task directory: `~/.local/share/terok/sandbox-live/tasks/<project>/<task_id>/`
  - `workspace-dangerous/` is `/workspace` in the container. Never execute anything from it on
    the host and never run git commands in it from the host; reading and writing files is fine.
  - `agent-config/` is `/home/dev/.terok` in the container and is private to the task. The
    mailbox is `agent-config/network/`, so `AGENT_NET_DIR` is `/home/dev/.terok/network`.
- Metadata: `~/.local/share/terok/core/projects/<project>/tasks/<id>_meta.yml` and
  `<id>_dossier.json`. `agent-config/work-status.yml` (`status`, `message`) is written by the
  agent; statuses are planning, coding, testing, debugging, reviewing, documenting, done,
  blocked, error.
- `sandbox-live/mounts/_claude-config` is `/home/dev/.claude` in every task of every project.
  Never write into the shared `_*-config` mounts: they also serve the user's other tasks.

### 9.2 Lifecycle

- `terok.lib.api` is terok's stable import boundary, but its functions print progress and raise
  `SystemExit`. Run every lifecycle call in a subprocess and never import terok into the app's
  own interpreter. terok's interpreter is the one in the shebang of `~/.local/bin/terok`.
- Create and start a CLI-mode task: `terok task run <project> --mode cli --name <n> --no-attach`.
  Start an existing one: `terokctl task attach <project> <id> --mode cli` is interactive, so use
  `ensure_task_running(project, task_id, mode="cli")` through terok's interpreter, or
  `terokctl task restart`.
- Stop: `terokctl task stop <project> <id>`. Delete: `terokctl task delete <project> <id>`.
- There is no JSON output for list and status. Read through a small helper script run with
  terok's interpreter that calls `get_tasks(project)` and `get_all_task_states(project, tasks)`
  and prints JSON. `effective_status` gives deleting, running, init, starting, stopped,
  completed, failed, created or not found. `TaskMeta` carries `work_status` and `work_message`.

### 9.3 Sessions over ACP

- Each agent CLI has an ACP wrapper in the image: `terok-claude-acp`, `terok-codex-acp` and
  others. `terok-claude-acp` runs `claude-agent-acp` with `/home/dev/.terok/instructions.md`
  appended to the system prompt.
- Open a session by spawning the wrapper directly:
  `acp.spawn_agent_process(client, "podman", "exec", "-i", <container>, "terok-claude-acp")`,
  then `initialize`, `new_session(cwd="/workspace", mcp_servers=[...])` or `load_session`, then
  `prompt`. The client implements `acp.Client` (`session_update`, `request_permission`).
- Do not go through `terok acp connect` and its proxy daemon: the proxy pins one session id per
  connection and cannot resume an earlier session.
- The container must already be running; nothing here starts it.
- An ACP session is its own agent process. It does not attach to the tmux session `main` that
  `terok login` opens, so the dashboard's chat and a terminal login are separate conversations.
- Ending the `podman exec` process ends the agent process, so keep it open for the lifetime of
  the session and store the ACP session id to resume after an app restart.

### 9.4 Instructions and skills per task

- terok writes `agent-config/instructions.md` when it prepares a task and may rewrite it on
  restart. `install_instructions` appends one marked block to that file and re-applies it after
  every start, without duplicating it.
- There is no per-task Claude config directory. Per-task material goes into `agent-config/`
  (the mailbox `skills/`), and for native skill discovery into `/workspace/.agents/skills`
  (vendor-neutral; Claude runs without project settings and uses the index), kept out of git
  through `.git/info/exclude`.
- Per-session MCP servers can be passed in ACP `new_session`.

### 9.5 Mounts and network

- Extra mounts are per project, not per task: `run.podman_args` in `project.yml` accepts
  `-v host:target[:ro]`, and applies when a container is created. A link embed for a terok agent
  therefore changes the project config, is visible to every task of that project, and needs the
  container to be recreated. The UI must say this before the user confirms, and must refuse it
  for projects the dashboard did not create unless the user confirms a second time.
- `shared_dir: true` in `project.yml` mounts `<tasks_root>/_shared` at `/shared` for all tasks
  of a project.
- Containers cannot reach each other. Reaching the host's localhost needs a shield grant. The
  mailbox needs neither, which is why messaging is file based.

### 9.6 What WP-B verified, corrected and decided

Verified by running (2026-12-04): the helper protocol below against real terok (`projects`,
`project`, `new`, `status`, `delete`), a project created by hand, and `terok-claude-acp` from the
test project image in a throwaway, network-less container (handshake and `session/new`).
**Not verified live:** starting a task, a prompt, resume and stop, because every start fails
with `Vault DB unavailable` (no vault passphrase reachable from the agent's session; the user
has to unlock the vault). The smoke test `AGENT_DASHBOARD_LIVE=1 pytest
tests/runtime_terok/test_live.py -s` runs the whole round trip once it is unlocked.

- Corrections to 9.1/9.2: `task new` creates only the metadata and `workspace-dangerous/`;
  `agent-config/` appears at the first start. `TaskMeta.workspace` is the task directory, not
  `workspace-dangerous/`. `terokctl task stop` on a never-started task fails ("has never been
  run"), so `stop` checks the container state first. `ensure_task_running` on a task without a
  container goes through the full launch path (`task_run_cli`), which needs the vault.
- Lifecycle runs through `runtime/terok/helper.py` with terok's interpreter (`-I`), which
  redirects fd 1 to stderr and prints one JSON line: commands `projects`, `project`, `new`
  (`task_new`), `start` (`ensure_task_running(mode="cli", unrestricted=...)`), `restart`,
  `recreate` (`task_restart(fresh=True)`), `stop`, `delete`, `status` (`get_task_meta`), and
  `set-podman-args` (round-trip YAML edit of `project.yml` through terok's own YAML module).
  Create is `task new` followed by `start` (not `task run`), so create and first start are
  separate steps as section 5 wants. `TEROK_PYTHON` overrides interpreter discovery; empty
  disables terok (the shared test fixture sets it).
- Corrections to 9.3: `claude-agent-acp` is 0.110.0 in the image. It offers `session/resume`
  (used, no replay) and `session/load` (fallback, replay muted since the transcript already has
  it), and sends the unstable `auth/status_update`, so the client enables unstable routes.
  Compaction is native: `compact` is among the advertised commands and the adapter accepts the
  prompt `/compact` (reported as `compaction_update`). Without a native command the session asks
  for a hand-over summary, opens a new session and seeds it (the session id then changes).
  `terok-codex-acp` runs `npx @zed-industries/codex-acp`, which downloads from npm on first use:
  it needs registry egress through the shield and is untested. Claude sessions live in the
  shared `/home/dev/.claude`, so a session id resumes across stop/start and container recreation.
- Sessions spawn `podman exec -i -w /workspace -e AGENT_NET_DIR=/home/dev/.terok/network
  <container> sh -c 'PATH="$AGENT_NET_DIR/bin:$PATH" ... exec terok-claude-acp'`, so `anet` is
  on `PATH` in dashboard sessions; the instructions block still names the full path for a
  terminal login. The wrapper's stderr goes to `<state>/runtimes/terok/logs/<agent>.acp.log`.
- 9.4 as written; additionally `/workspace/.agents/skills` is a symlink to the mailbox `skills/`
  (container path), created only when the workspace has none.
- 9.5: a link mounts at `/embedded/<name>` (`--volume host:/embedded/<name>:ro|rw,z`). The
  container is recreated at the agent's next start, not immediately. `TerokRuntime.link_preview`
  (and `POST /api/runtimes/terok/agents/{id}/link-preview`) returns what would change, and
  `embed(..., confirm_project=<project>)` is required for projects outside
  `{agent-dashboard-test}`. Copies go to `workspace-dangerous/embedded/` with `/embedded/` in
  `.git/info/exclude`; `target_path` is the host path, the detail names the agent's path.
- Agent state: per agent `<state>/runtimes/terok/tasks/<agent id>.json` (project, task id,
  container, task dir, links, pending recreate, last instructions); `runtime_ref` is
  `<project>/<task id>`. While create/start/stop/delete run, `status()` reports `starting` with
  terok's latest progress line, and every line is published as `runtime.progress`
  `{agent, runtime, text}`. terok status maps: running→running, init/starting→starting,
  created/stopped/completed/deleting→stopped, failed→error, not found→missing.
- Without terok the runtime is not registered and `GET /api/health` lists
  `failed["runtime.terok"]` with the reason. The registry's default skips an unavailable
  runtime. The create dialog gets the project `enum` and `x-owned`; there is no default project
  unless `AGENT_DASHBOARD_TEROK_PROJECT` is set, so a user's research project is never picked
  silently.
- Test project: `~/.config/terok/projects/agent-dashboard-test/project.yml` (gatekeeping, upstream
  `file://~/.local/share/agentDashboard/test-upstream.git`, polling off), gate synced, image
  `agent-dashboard-test:l2-cli` built on the existing L1 image. Written by hand, not through
  `project derive`, because derive pins the source project's gate mirror and shares its SSH keys.

### 9.7 Unlocking the vault from the dashboard

Every task needs terok's credential vault, locked after a reboot. The passphrase never passes
through the dashboard, the browser or a log: `POST /api/runtimes/terok/vault/unlock` (no
parameters) opens a GNOME Terminal window on the desktop running the fixed command `terok vault
unlock` (as the bridge opens its SSH terminals), and the user types the passphrase into terok
there. No display or no GNOME Terminal: 409 naming the command to run by hand. The state comes
from `terok vault status --json` (read only, about 1 s; `locked`, `lock_reason`;
`GET /api/runtimes/terok/vault`). After the terminal opens the backend polls every 2 s (up to
15 min), and while known locked every 60 s (an unlock in the user's own terminal). The unlock
caches the passphrase in the kernel user keyring `@u`, shared by every process of the uid, so
the dashboard's later starts see it. On the change to unlocked, agents whose start failed on
the vault go back to `stopped` (`created` without a task), their vault attention items are
resolved, and `terok.vault` lists them in `cleared`; the UI offers "Start again" and never
starts them itself. UI: Unlock vault on the failed card, at the top of the inspector and on the
attention item; a "vault locked" indicator in the header when the project runs on terok. Code:
`runtime/terok/vault.py` (seams `read_status`, `open_terminal`), `frontend/src/app/vault.tsx`.

### 9.8 Guidance instead of per-CLI files

Every agent gets the user's guidance in its instructions, whatever its CLI: the dashboard-wide
text (`Settings.guidance`), then its project's (`Project.guidance`), as the first section after
the role. Both are edited in the settings; running agents get the new text installed and read
it when their session starts next. This is the only place for such guidance: the dashboard uses
no vendor file such as `CLAUDE.md`.

terok mounts one `~/.claude` into every task. Claude would load the user's `CLAUDE.md`,
user-scope MCP servers and skills from there, plus an auto memory keyed by `/workspace`, which
every project shares. That is how an agent of one project read memory of another. Claude agents
therefore run with `settingSources: []` (ACP `_meta.claudeCode.options`; headless:
`--setting-sources ""`) and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`: no CLAUDE.md, no memory, no user
or project settings. The login in the shared folder still works. Skills reach them through the
index in their instructions, as for every CLI.

### 9.9 Agent CLI config files edited in place

terok mounts one config folder per CLI into every task (`<terok data>/sandbox-live/mounts`,
`AGENT_DASHBOARD_TEROK_MOUNTS` overrides). Dashboard settings → LLM Providers → OpenCode → *Edit
opencode.json* opens that file in the dashboard, like the gateway's files in the Compute view:
the JSON as it is on disk, saved in place (mode kept), refused when it changed meanwhile.
Literal secrets show as `<hidden N>` and are kept; `{file:…}`/`{env:…}` references are the way to
keep new keys out of the file. Only files named in `cliconfig/files.py` are served. Code:
`cliconfig/`, `frontend/src/features/settings/CliConfigEditor.tsx`.

## 10. Project layout and ownership

```
bin/agentDashboard               launcher
pyproject.toml  Makefile
src/agent_dashboard/
  app.py  config.py  events.py   WP-0  app factory discovers feature routers automatically
  domain/  store/                WP-0  later packages add models and tables in their own files
  graph/                         WP-0  nodes, groups, edges, ports, stacking
  runtime/base.py  fake.py       WP-0
  runtime/terok/                 WP-B
  sessions/                      WP-0 core, WP-F auto-compaction and permissions
  messaging/  agentside/anet     WP-C
  capabilities/  presets/  skills/   WP-D
  files/  bridge/                WP-E
presets/  skills/                WP-D  built-in data
frontend/src/
  api/  ui/  app/                WP-0  generated client, UI kit, shell, panel registry
  features/canvas/  inspector/   WP-A
  features/chat/                 WP-F
  features/messages/             WP-C
  features/skills/  presets/     WP-D
  features/files/  bridge/       WP-E
tests/                           one directory per backend package
```

Feature code registers itself (a backend `router` per package, a frontend panel through the
panel registry), so parallel packages do not edit the same wiring files.

## 11. Work packages

- **Phase 0, one agent:** WP-0 foundation. A walking skeleton: create an agent on `FakeRuntime`,
  prompt it, see events over the WebSocket, see the node on a React Flow canvas.
- **Phase 1, in parallel, all in this one folder:**
  - WP-A dashboard: canvas, palette, stacking into groups, group view with ports, edges,
    inspector, attention list, visual design
  - WP-B terok runtime: task lifecycle, status, sessions, instructions, live smoke test
  - WP-C messaging: router, mailbox, `anet`, coordinator reach, wake timer, message views
  - WP-D capabilities, presets and skills: control requests, the eight presets, skill
    repository and sync, skill UI
  - WP-E files and bridge
  - WP-F chat: chat window with the incoming-message side list, permissions, auto-compaction
- **Phase 2, one agent:** integration. Wire real terok end to end, live smoke test of an
  orchestrator delegating to a worker over a channel, fix what a review finds.

### 11.1 Interfaces between the Phase 1 packages

These names are fixed so that packages built at the same time fit together. Look services up
with `services.get(name)` at call time and degrade gracefully when one is not there yet.

- **Attention (WP-C owns the backend in `attention/`, WP-A the list UI in `features/attention/`):**
  service `attention` with `raise_item(agent_id, kind, summary) -> AttentionItem`, `list(open_only)`
  and `resolve(id)`; events `attention.created` and `attention.resolved`; the endpoints of
  section 8.
- **Messaging (WP-C):** service `messaging` with
  `send(sender, target, body, reply_to=None) -> Message` (`sender` is an agent id or `user`,
  `target` a channel id or name, or a node id or name for a coordinator or manager) and `messages(agent=None,
  channel=None, limit=...)`; event `message`.
- **Control (WP-D):** service `control` with `async handle(agent_id, operation, args) -> dict`.
  It raises `ControlDenied` or `ControlError` (both defined in `capabilities/`), and the
  messaging router turns the result or the error into the reply file. Operation names are
  `<capability area>.<verb>`, for example `network.read`, `tasks.spawn`, `skills.write`.
- **Presets (WP-D backend, WP-A palette UI):** `GET /api/presets` returns a list of
  `{id, name, description, icon, colour, ...}` where `icon` is a lucide icon name.
  `POST /api/presets/{id}/instantiate` with `{position, parent, name?, runtime?,
  runtime_options?}` creates the agent with the preset's defaults and returns the node. The
  palette drags a preset with the data type `application/x-agentdashboard-preset` holding the
  preset id; dropping it on empty canvas instantiates it there, dropping it on an agent
  instantiates and stacks. WP-D creates the orchestrator when a network has no nodes.
- **Skills (WP-D):** service `skills` with `effective(agent_id) -> list[Skill]` and
  `sync(agent_id)`; skill files go to `<mailbox>/skills/<name>/`.
- **Mailbox (WP-C):** installs `<mailbox>/bin/anet` and `state.json`, and provides the network
  section of the instructions. WP-D adds the skill index and role sections through
  `instruction_providers`.
- **Embeds (WP-E service and UI, runtimes implement `embed`):** dropping desktop files on a
  canvas node opens the view `embed` with params `{node, files}` (WP-A calls
  `openView('embed', ...)`, WP-E registers the view).
- **Node fold-outs:** `registerNodeFoldout` in `frontend/src/app/registry.ts`. WP-A renders the
  registered fold-outs on canvas nodes; WP-E registers `bridge`.
- **terok task info (WP-B):** `TerokRuntime.task_info(agent) -> {project, task_id, container,
  task_dir, workspace_dir}` or None when the task does not exist yet. The bridge uses it.
- **Chat (WP-F):** keeps the view id `chat` and the node action `open-chat`. Permission requests
  that wait for the user are raised as attention items of kind `permission`.

### 11.2 Decisions made in WP-A (dashboard)

- `ViewDef` has an optional `badge` component, rendered inside the header nav button (the
  attention count uses it). Smallest edit in `app/registry.ts` and `app/Shell.tsx`.
- The palette registers the palette section id `create`, superseding the shell's built-in one;
  it keeps "New agent" and "New group". Clicking a palette entry adds it beside the scope's
  nodes; dragging follows 11.1. A blank agent dropped on an agent opens the create dialog and
  stacks the new agent once created. Preset `colour` names map to `--preset-<name>` tokens;
  preset `icon` names resolve through a curated lucide map (`features/canvas/icons.tsx`),
  unknown names show a robot.
- `ui` exports `confirmAction()` and `<ConfirmHost/>` (mounted by the canvas): an in-app
  confirmation where Enter confirms and Escape cancels. The `delete` node action is
  re-registered with it, and a `restart` action is added.
- The canvas shows one scope at a time. Clicking a group card enters its group view and selects
  the group; breadcrumbs, Escape and Enter (on a selected group) navigate. In the group view the
  boundary is a frame around the members; ports sit on its left border (both borders above
  six), and unconnected ports are dashed and labelled "no receiver". Releasing a member outside
  the frame moves it to the enclosing scope. Ports are derived on the client from the edges by
  the backend's rule, so the view updates before the network refresh.
- Desktop files dropped on a node open `embed` with `{node, files, entries}`; `files` and
  `entries` are `File` / `FileSystemEntry` arrays passed through `ViewParams` as they are.
- The inspector tab bar wraps onto a second row instead of scrolling.

### 11.3 Projects (WP-G, after the fix pass)

Added by the user after Phase 1. A project is one dashboard: its own graph of agents, groups and
channels, with its own orchestrator. Opening a new project gives a new, plain dashboard, the way
a new tab does in a browser; the projects are shown as tabs.

- **Opening the page puts the user in a project.** A fresh install opens in a first project
  named `empty_project`, with its orchestrator, ready to use; the name is changed by clicking
  the tab. "New project" opens another tab with a blank dashboard in the same way. There is no
  setup step before the first agent can be started.
- **One runtime setting per project, none per agent.** A dashboard project is bound to exactly
  one terok project, and every agent in it runs there. The binding is a project setting (the
  tab's settings), never an agent setting: the agent settings form and the create dialog have
  no terok project field. An agent may still be put on another runtime kind (`fake`, later
  `local`) under an "advanced" disclosure.
- **The terok project is provisioned by the dashboard.** For a new dashboard project the terok
  runtime creates a terok project of its own (named from the dashboard project's id, so
  renaming the tab never touches terok), with an empty local repository as upstream and the
  read-only shared mount already in its config. This happens in the background the first time
  it is needed; the first Start waits for it and shows progress. Source code and data reach
  the agents through links, copies and bundles (section 11.7). Instead of a provisioned
  project, the project settings can adopt an existing terok project (for example `new`) when
  the agents should work in that project's repository and push through its gate; adopting asks
  for confirmation before the shared mount is added to that project's config.
- **Project**: `id`, `name`, `order`, `runtime` (`terok` by default), `runtime_binding` (for
  terok: the provisioned or adopted terok project and which of the two it is), `skills`. Every
  node, channel, edge, message and attention item belongs to exactly one project. By default
  channels never cross projects, and a level 0 coordinator reaches its own project only.
- **The shared folder is per project**: `<state>/projects/<id>/shared/`, mounted at
  `/agentdash`. What is shared at the "shared" level (every project) is mirrored into each.
- Deleting a project stops and deletes its agents and, after a confirmation that says so,
  deletes a terok project the dashboard provisioned. An adopted terok project is left alone.
- **Cross-project reach** is an agent option, `options.cross_project`, off by default and
  available only to level 0 agents. With it on, the agent sees the other projects and their
  nodes in `anet peers` and may open a dynamic channel to a node in another project
  (`anet open <project>/<node>`), with the same reach there as a level 0 coordinator of
  that project. Such a channel belongs to the opener's project; the other project's dashboard
  shows it as a dashed edge from a border marker that names the opener and its project. The
  user sets the option; an agent may switch it on for another agent only if it has the option
  itself and holds `agents.configure`. Static, user-drawn channels stay inside one project.
- **Skill levels.** The skill repository is one, shared by everything. A skill is assigned at
  one of four levels, and an agent's effective skills are the union, each shown with where it
  comes from:
  1. shared: applies to every agent in every project
  2. project: every agent in that project
  3. group: every member of the group, recursively
  4. task: the single agent (its own assignments and its preset's)
- **Skill maintenance (built in WP-M).** The preset `skill-manager` keeps its name; it is not
  a manager in the sense of section 11.6, and its card carries no manager marker. Its job has
  two halves, and both are described in its instructions (when and why) and in the `skill-authoring`
  skill (how), so that any agent holding `skills.write` works the same way:
  - improve: learn from failures and repeated mistakes, as now
  - trim: keep skills small. On a slower rhythm than the improvement rounds (every nth wake),
    it reviews one skill for text that is duplicated, out of date, generic, or never needed by
    the agents that have the skill, and shortens it without losing a rule that is still in use.
    The stated reason records the size before and after and what was dropped.
  The Skills view shows each skill's size (words, and files), its growth over its history, and
  marks skills above a soft limit (default 600 words for `SKILL.md`) so the user sees where
  trimming is due. Trimming never removes or weakens a hard rule.
- Existing data migrates into a first project named "Default".
- API: `GET/POST/PATCH/DELETE /api/projects`; the network, message, attention and preset
  endpoints take the project. Deleting a project stops and removes its agents and needs a
  confirmation that names the number of agents.

#### Decisions made in WP-G1

- **Name prefix of provisioned terok projects: `agentdash-`**, followed by the dashboard
  project's id (`agentdash-<id>`, matching `agentdash-[a-z0-9]{4,40}`). Only projects with this
  name are ever created, deprovisioned or deleted by the dashboard; the helper refuses any
  other name for those commands. Adopted projects keep their own name and are never deleted.
- **Provisioning is lazy**: nothing is created with the dashboard project. The first Start of
  an agent of a project without a ready binding provisions (`ProjectService.ensure_bound`, one
  at a time per project; other starts wait), reporting progress on the card
  (`runtime.progress`) and in the binding status (`provisioning`, `ready`, `failed` with the
  reason). A failure fails that Start with the reason and "tried again at the next start"; the
  next Start retries. A ready binding is re-checked (the terok project still exists) at each
  first start of a task.
- **What provisioning creates**: a bare repository `<state>/projects/<id>/upstream.git` with one
  empty seed commit on `main` (terok's gate needs a branch), `project.yml` in terok's user
  projects directory (`security_class: gatekeeping`, `upstream_url: file://…`, polling off,
  base image `ubuntu:24.04`, `run.podman_args` with the read-only `/agentdash` mount of the
  project's shared folder), and the gate sync.
- **No image build per project**: terok names images by project
  (`<project>:l2-cli`) but labels them with a build-context hash that does not depend on the
  name. Provisioning looks for an existing image with the same hash (from `agent-dashboard-test`
  by default; `AGENT_DASHBOARD_TEROK_IMAGE_FROM` lists other source projects) and tags it: 0
  bytes, under 0.1 s. Only when none matches does it run `terok`'s image build (minutes, a few
  GB; not exercised live in WP-G1). Measured live: provisioning 1.05 s, deprovisioning 1.05 s.
- **Deprovisioning** (deleting the dashboard project, or adopting another terok project while
  none of its agents has a task): `terok` project delete (which archives first), then the
  archive, the clone cache and the image tag are removed.
- **Fresh vs. migrated**: a fresh install gets `empty_project`; a database from before projects
  gets `Default` holding everything. If all migrated agents named the same terok project in
  their old `runtime_options.project`, `Default` adopts it (so existing tasks keep running
  there); otherwise it provisions at the first Start. The old `<state>/shared/` is left in
  place unused (it holds only generated files); every project's folder is regenerated.
  Tasks that already existed in an adopted project keep the old mount source until their
  container is recreated (the setup step offered at the next start rewrites the mount).
- **Project runtime**: `runtime` null means the dashboard's default runtime (terok when
  available, else fake). Changing it moves agents without a task to the new runtime; agents
  with a task keep theirs. The project settings offer the fake runtime for trying things out.
- **Changing the binding** is refused while any agent of the project has a task in the current
  terok project (delete those agents, or use a new project for the other terok project).
- **Deleting a project** deletes its nodes, channels, messages, attention items and
  transcripts. The last project cannot be deleted. `release=false` keeps a provisioned terok
  project (not offered in the UI).
- **Scoping in the graph core**: `GraphState.scope()` and the edge checks are project-aware, so
  coordinator and manager reach, broadcast, `network.read` and all control operations (which
  work on `state.view(project)`) stay inside the caller's project. A dynamic channel may join
  two projects only when its opener is a level-0 agent with `options.cross_project`; it records
  `peer_project`, and the other project's network lists the foreign end in `foreign`. Static
  channels, groups, moves and stacking never cross projects.
- **Canvas**: the other project shows a cross-project channel on its agent's card as a dashed
  box naming the foreign agent and project, with the opener in the tooltip (not a separate
  border marker node). Agents with `cross_project` carry a dashed "cross-project" marker.
- **Names**: new projects are `new_project`, `new_project_2`, …; project names need not be
  unique, node and channel names are unique per project.
- **Not done here**: project-level skills (`skills` on the project, level 2 above) and the
  "Skill maintenance" items belong to the next package, as does 11.7.

### 11.4 Subagents (WP-H, after projects)

Added by the user after Phase 1. Any agent may spawn subagents with its own agent CLI (for
Claude Code this is the default Agent tool). A subagent lives inside its parent's task, so it is
not a task of its own and nobody creates it from the dashboard.

- **Appearance.** A subagent shows up on the dashboard by itself when its parent spawns it, as a
  smaller node attached to the parent by one fixed link. It follows the parent (same project,
  same scope, moves with it) and is marked finished when it ends; finished subagents collapse
  into a count on the parent that can be expanded.
- **No edges.** A subagent is never an endpoint of a channel: the API refuses it and the canvas
  offers no connection handle. It has no mailbox of its own. Everything that leaves the task
  goes through the parent, and to the rest of the network it is the parent that speaks.
- **No runtime or bridge settings.** It inherits the parent's task, including its bridge
  channels, files and skills. The inspector shows what it is doing, who spawned it and with
  what instruction, not a settings form.
- **The user can interact with it.** Opening a subagent shows its own transcript live. Sending
  it a message works directly where the agent CLI allows addressing a running subagent, and is
  otherwise relayed through the parent's session, marked as addressed to that subagent. What
  the ACP wrapper in the terok image exposes about subagents (their events, an id to address
  them by) has to be established first by reading the wrapper and by a live run; the design
  above must degrade to "visible and readable, messages relayed" if there is no direct path.
- **Model.** Node kind `subagent` with `parent_agent`, `spawned_by_call`, `description`,
  `state` (`working`, `finished`, `failed`). Runtime side: session events `subagent_started`,
  `subagent_event` (a normalized event tagged with the subagent id) and `subagent_finished`,
  and an optional `AgentSession.message_subagent(id, text)`. `FakeRuntime` gets a directive
  that spawns a scripted subagent so everything is testable without terok.
- This is different from `tasks.spawn` (section 6.1), where an agent with that capability asks
  the host to create a new, full agent with its own task.

#### 11.4.1 What ACP exposes (read from the source of claude-agent-acp 0.110.0; nothing run live)

Source copied to `/tmp/claude-1001/s/001364227705/scratchpad/wp-h-research/pkg/caa/dist/`
(scratch; re-extract from the image if gone). The adapter has two modes:

- **Legacy mode (what the dashboard gets today, because it sends no `subagents` capability).**
  The Agent/Task call is an ordinary `tool_call` (kind `think`, `_meta.claudeCode.toolName`
  `Agent`, `rawInput` with description, prompt, `subagent_type`, `run_in_background`, name).
  Everything the subagent does carries `_meta.claudeCode.parentToolUseId`. The finish is the
  call's `tool_call_update`; its `_meta.claudeCode.toolResponse` has `agentId` and `status`.
  Background is the default in this CLI: such a call completes at once with `async_launched`
  and there is no end event; the parent's prompt is held open until its background subagents
  end. Today `acp_events.py` ignores `_meta`, so subagent activity is shown as the parent's.
- **Subagent mode (recommended).** Sending `ClientCapabilities(subagents=...)` switches the
  adapter to the draft ACP subagents extension, which `acp` 0.12.1 already models. The parent
  session then gets `subagent_update` (child session id, title, type, state), the child's
  text, tool calls and permission requests arrive as session updates under the child's own
  session id, prompt and reply as `session_message`, and the end as `subagent_update` with
  state idle and a stop reason. The parent's prompt returns while children run. Nesting is
  tracked to any depth. Today `session.py` would drop child-session updates.
- **Mapping.** `subagent_started` from the first `subagent_update` for an unknown child (parent
  = the session the notification names); `subagent_event` from any update under a child
  session id, permission requests included; `subagent_finished` from the idle state
  (`end_turn` finished, `error`/`cancelled` failed). Keep a legacy fallback keyed on
  `parentToolUseId` for adapters without the capability.
- **What the user can do with a subagent.** Cancel it directly (`session/cancel` on the child
  session, subagent mode only). There is no direct prompt to a subagent in either mode. A
  message is relayed through the parent, which has a `SendMessage` tool and the subagent's id;
  while the parent's turn is held open the relay goes in as steering (`_session/steering`).
  The UI must say that the message goes through the parent.
- **Codex.** `terok-codex-acp` fetches `@zed-industries/codex-acp` at run time, unpinned;
  upstream drops its collaboration events, so Codex subagents are not visible.
- **To confirm in a live session** (vault unlocked): one ACP session with the capability and
  one without, raw JSON-RPC logged, prompt "launch two background agents, one of which
  launches its own agent; then a foreground one". Checks: the wire sequence in subagent mode
  and whether child text streams, nested calls, parallel background agents and when the
  parent's prompt settles, steering a held turn and whether `SendMessage` reaches a running
  subagent, and permission requests from a child.

#### Decisions made in WP-H

- **Not graph nodes.** A subagent is a node of kind `subagent` on the canvas and in the API
  (`SubagentNode`, `domain/subagents.py`), but it is stored by the subagent service
  (`sessions/subagents/`, table `subagents`), not in the graph. Scopes, membership, broadcasts,
  manager operations and the palette therefore never see it; `POST /api/edges` refuses it
  with a 400. Deviation from 11.4's "Node kind": not part of the `Node` union.
- **States** `working`, `waiting` (a permission request of the subagent waits), `finished`,
  `failed`. A subagent's permission request never makes the parent `waiting`; it raises an
  attention item on the parent naming the subagent and is answered through
  `POST /api/subagents/{id}/permission`. The parent's state is its own turn's: in subagent mode
  the parent is idle while background subagents run; in legacy mode the adapter holds the
  parent's prompt open, so the parent stays `working` until they end, and they end with it.
- **Events.** Runtimes emit `subagent_started` / `subagent_event` / `subagent_finished` with
  their own ref (`domain/sessions.py`); a repeated `subagent_started` updates the fields and
  revives a finished subagent (a resumed one). The SessionService hands them to the subagent
  service, which keeps the subagent's transcript in `transcript` under the subagent id and
  records start and end in the parent's transcript. WebSocket: `subagent.created` /
  `.updated` / `.deleted`.
- **ACP.** `TerokSession` sends `ClientCapabilities(subagents={})`; `runtime/terok/subagents.py`
  maps both forms at once (subagent mode by child session id, legacy by
  `_meta.claudeCode.parentToolUseId`), and anything it cannot map stays the parent's or is
  dropped, never the parent's stream. `AGENT_DASHBOARD_ACP_SUBAGENTS=0` forces legacy mode.
  `AgentSession` gained optional `cancel_subagent`, `message_subagent` and `steer`.
- **Messages to a subagent** always go through the parent: steered into its running turn
  (`_session/steering` with `idleBehavior: promptRequired`), else queued as a user prompt that
  asks the parent to pass it on unchanged with `SendMessage` to the subagent's id. The relay's
  state (`queued`, `handed_over`, `forwarded` once the subagent shows it received it, `failed`)
  is shown under the message box. Stop works only in subagent mode (`session/cancel` on the
  child session); otherwise the Stop button is disabled with the reason.
- **Lifecycle.** Running subagents hang below the parent card (indented by depth, nested ones
  linked to their spawner), in the parent's scope and inside an open frame too (the frame does
  not grow for them). Finished and failed ones collapse into a chip "N finished subagents";
  a click shows the newest six. The newest 30 finished per agent are kept (older ones and their
  transcripts are deleted); a stopped parent fails its running subagents, a deleted parent
  deletes them, and after a dashboard restart running ones are marked failed (end unknown).
- **Fake runtime:** `spawn [bg] <title>[: <role>]` with an indented script (directives work
  there, `spawn` nests, `fail` fails the subagent, `permission` asks).
- **Unverified live.** The mapping rests on reading claude-agent-acp 0.110.0. Fixtures in
  `tests/runtime_terok/fixtures/subagents/` are hand-written from it; `tools/probe_subagents.py`
  records a real session in both modes in the same format, to be dropped in as fixtures.

### 11.5 Decisions made in Phase 2 (integration)

- **Every agent gets the network.** `network-messaging` is a base skill of every agent, blank
  ones included (source kind `network`, shown as "every agent"), so `anet` and the network
  instructions are always there.
- **`tasks.spawn` and `tasks.start` answer at once.** The start runs in the background (a terok
  start can outlast the 120 s control reply timeout); the reply says `starting: true`. If the
  start fails, the caller gets a `[network]` notice naming the agent and the error.
- **Session id follows compaction.** When compaction falls back to a new ACP session, the new
  session id is stored on the agent, so a restart resumes the compacted session.
- **Slots in groups are 290 x 170** (wider than a card) and a new or moved-in member takes the
  first slot no member covers (`GraphState.free_slot`, mirrored by `freeSlot` in the canvas).
- **Inherited embeds** are removed in the group they come from; a member's Copied in tab names the
  group and links to it.
- **Start progress** (`runtime.progress`) shows as a line on the starting card.
- **End-to-end test.** `make e2e` drives the built app on the fake runtime in headless Chromium
  (Playwright, `frontend/e2e/`); it is not part of `make check`.

### 11.6 Managers and coordinators (WP-M, after the fix pass)

Added by the user after Phase 1. Two elevated kinds of node, both bounded by the hierarchy.

- **Naming.** What earlier versions of this document called the super connection mode is a
  **coordinator**. WP-M renamed it everywhere: the option becomes `options.coordinator`
  (stored `super_mode` values migrate), `super_scope` becomes `scope`, and the UI, the agent
  instructions, the presets and this document use "coordinator". The `anet` commands keep their
  names.
- **Scope of a node**: the nodes at its own hierarchy level in its own scope (its siblings) and
  everything inside sibling groups at any depth.
- **Coordinator** (`options.coordinator`): may send messages to every node in its scope
  regardless of the edges drawn. It cannot create, edit or delete anything.
- **Manager** (`options.manager`): everything a coordinator can do, and in addition it may
  create, edit, delete, start and stop agents and groups in its scope, and add and remove
  channels there. A manager may make another agent a manager only at a lower hierarchy level,
  inside a group in its scope, never at its own level.
- **Limits that keep this from escalating.** A manager cannot edit or delete itself or another
  manager at its own level; managers at lower levels are below it and it may manage them. It
  cannot hand out a capability or option it does not hold itself, except that an orchestrator
  (a manager at level 0) may hand out any capability. Only the user creates a manager at
  level 0.
- **Every control operation that targets a node is bounded by the caller's scope**, whatever
  capability allows it. The capabilities of section 6.1 say which kinds of operation an agent
  may request; the scope says where. `options.manager` implies `network.read`, `tasks.spawn`,
  `agents.configure`, `agents.delete` and `channels.manage`; both options imply `messages.scope`,
  which any other agent can be given on its own: it brings the reach and the two skills about it,
  not the rest of the role (restarting agents, making coordinators).
- **Orchestrator** is a manager at level 0 with its own skills and instructions and
  `attention.manage`. **Manager** and **Coordinator** are new presets: a plain manager, meant
  to be placed inside a group to run it, and a plain coordinator. The plumber stays a
  capability-based preset (settings and skills, no create or delete) and is bounded by scope
  like everyone else.
- **Broadcast.** A coordinator or manager can send one message to every agent in its scope:
  `anet broadcast <text>`, optionally narrowed with `--group <group>` to a group inside the
  scope. It needs no edges, like the rest of the role's reach, and never leaves the scope.
  - It is stored as one message with many recipients, marked as a broadcast, and shown once in
    the Messages view and in the sender's chat ("broadcast to 7 agents"), not once per
    recipient. Each recipient sees who sent it and that it was a broadcast.
  - A recipient may answer; the answer goes to the sender only, never to the other recipients.
  - Broadcasts have their own limit (a few per minute) and do not count as exchanges for the
    loop brake. A broadcast is never answered automatically by another broadcast.
  - A short built-in skill `network-broadcast` comes with either role, like the role skills
    below: when a broadcast is the right tool (a changed convention, a stop or pause, a shared
    resource that is down, a result everyone needs) and when it is not (handing out work,
    anything meant for one or two agents), and the command.
- **Role skills.** Two short built-in skills, `network-management` and `network-coordination`,
  tell a manager or coordinator what its role is, what it may do and how far it reaches, with
  the exact `anet` commands. They come with the role: switching `options.manager` or
  `options.coordinator` on includes the matching skill (source "manager role" or "coordinator
  role"), and it goes away with the option. Keep each under about 300 words.
- On the canvas a manager and a coordinator are told apart at a glance (two different markers),
  and the inspector says in words what each may do and how far it reaches.

Decisions made in WP-M:

- **Options.** `options.coordinator` and `options.manager` are two booleans; a manager is
  treated as a coordinator too (`AgentOptions.role` is `plain`, `coordinator` or `manager`,
  `reaches_scope` in `capabilities/registry.py` asks for `messages.scope`). Stored `super_mode` values migrate to
  `coordinator` when read (a validator on `AgentOptions`, so nodes rewrite themselves at their
  next save). The API returns only `coordinator` and `manager` (both required in the generated
  TypeScript type); the read-only `super_mode` alias was removed once the canvas read the new
  fields (WP-A2).
- **Authority, in five sentences.** The scope of a node is its siblings and everything inside
  sibling groups. A coordinator may message every node in its scope without a drawn channel and
  may use no capability that changes something. A manager may also use `network.read`,
  `tasks.spawn`, `agents.configure`, `agents.delete` and `channels.manage` there, whatever its
  own list says. No agent may target itself, a group containing it, a node outside its scope, a
  node holding more than it (a capability it cannot use, a higher role, `unrestricted`), or a
  manager at its own level. A role is handed out only by an agent that has it, the manager role
  only to a node below the giver's level, so only the user makes level 0 managers; the user
  may always set both options.
- **New operations.** `agents.delete {node}` (capability `agents.delete`; stops and removes the
  runtime side of every agent first, like `DELETE /api/nodes`). `groups.create {name, parent?,
  members?}` (capability `tasks.spawn`; members must stand beside the new group and pass the
  target check, since moving a node is changing it). `tasks.spawn` with a `prompt` needs a
  `name` (the agent's part of the work); without one the reply asks to rename the agent.
  `control.list` also returns the role;
  `network.read` lists each agent's `level` and `role` instead of `super_mode`;
  `skills.list` returns `words`, `files` and `over_limit`.
- **`state.json`** has `role`, `coordinator`, `manager`, `level`, `capabilities` (effective) and,
  for coordinators and managers, `scope` (was `super_scope`). `anet peers` prints the role,
  level and scope.
- **Role skills** are effective skills with source kind `role`; the skill service re-syncs an
  agent when its role changes. A manager gets `network-management` (it covers the reach too)
  and `network-broadcast`, a coordinator `network-coordination` and `network-broadcast`.
- **Broadcast.** Outbox kind `broadcast` (`body`, `args.group`), service method
  `messaging.broadcast(sender, body, group=None)`. Recipients are the agents in the sender's
  scope (or inside `group`, which must be in the scope). It is stored as one `Message` with
  `channel: null` and `broadcast: true`; the inbox file, `anet inbox` and the nudge say
  "broadcast" (the nudge adds how to answer). Budget: 3 broadcasts per 60 s per sender, kept
  apart from the 30-message budget; a broadcast does not count for the loop brake, but a braked
  agent cannot broadcast. An answer is a normal `send` with `reply_to` set to the broadcast: if
  the replying agent was a recipient, it goes to the broadcaster only, without a channel, and
  the target must name the broadcaster (anything else is refused with the right command);
  answers count as ordinary messages. The Messages view and the chat side list show a
  broadcast once ("broadcast to 7 agents", badge "broadcast"). No channel is created and
  `Channel` is untouched.
- **Skill size** is the number of words of the `SKILL.md` body (frontmatter excluded); the
  soft limit is `SOFT_LIMIT_WORDS = 600` in `skills/store.py`. `Skill` carries `words`,
  `soft_limit`, `over_limit`, and each `SkillRevision` the `words` of the version it replaced
  (null for a creation), from which the Skills view draws the growth. The skill manager trims
  every fourth round, counted in its notes file. Its old rule "do not rewrite a skill
  wholesale" now applies to improvement edits; a trim may rewrite one skill per round, never
  dropping a hard rule or a rule in use.

### 11.7 Sharing host files: levels, bundles and links (WP-G, with projects and skill levels)

Added by the user after Phase 1. Extends section 7.1.

- **Sharing follows the hierarchy, like skills.** A host path can be shared at one of four
  levels: shared (every project), project (every agent at the top level and below), group
  (every member, recursively) and task (one agent). Dropping a path or a bundle on the empty
  canvas shares it at the level being viewed: the project at the top level, the group inside a
  group view. Dropping it on a node shares it with that agent or group. What an agent can see
  is the union, each entry shown with the level it comes from.
- **Links are the normal case.** A link is read-only for the agent, which copies what it wants
  to change into its workspace. Copy stays available for material that should be frozen at the
  moment of sharing.
- **Where an agent finds them.** In the read-only shared folder: `/agentdash/links/<level>/
  <name>` in a terok task. `anet files` lists what is shared with the calling agent and where.
- **How a link is realised for terok.** A symlink to a host path would dangle inside the
  container, and rootless podman cannot add a mount to a running container. Two ways, chosen
  per link:
  - *mirror* (default): the host keeps a hard-linked mirror of the path inside the shared
    folder. It costs no extra disk on the same filesystem, appears in running tasks at once,
    and is refreshed when the source changes (a watcher, plus "refresh now"). Edits to existing
    files show immediately; new, renamed and replaced files show after the next refresh. A
    source on another filesystem is mirrored by copying, and the UI says so with the size.
  - *mount*: a real read-only podman mount of the path, fully live, but added to the terok
    project's config and only present in containers created afterwards. It is the right choice
    for very large or fast-changing trees and for links chosen before an agent's first start.
  A local runtime uses real symlinks.
- **File bundles.** A bundle is a named, reusable list of host paths, each with its mode (link
  or copy) and the name it gets. Bundles live in `~/.config/agentDashboard/bundles/` and are
  edited in the Read-only shares view. They appear in the palette, are dragged like presets (onto a node or
  onto the canvas for the level), can be ticked in the create dialog, and an agent preset may
  name bundles that its agents get.
- The path rules of section 7.3 apply unchanged: only allowed roots, no credential folders, and
  the user confirms before anything changes a terok project's config.

#### Decisions made in WP-G2

- **Skill levels** are stored by the skills package (table `skill_levels`, scopes `shared` and
  `project:<id>`), not as a field on `Project`. API: `GET/PUT /api/skill-levels/shared` and
  `/api/skill-levels/project/{id}`. Sources `project` and `shared` join `EffectiveSkill`;
  order: own, groups, project, every project, preset, role, every agent. A group's effective
  skills include the project and shared levels. Edited in the inspector's Skills tab.
- **Shares** (package `sharing`, table `shares`): one host path at a level, mode `mirror`
  (default), `mount` or `copy`. Paths below the shared folder: `links/shared/<name>`,
  `links/project/<name>`, `links/group/<group id>/<name>`, `links/task/<agent id>/<name>`
  (ids added so names cannot collide). The folder is one mount per project, so a group or task
  share is readable by every task of the project; only the listing (`anet files`, the
  instructions, the inspector) is per agent. Shared-level shares are mirrored into every
  project's folder, also projects created later.
- **Mirror** (`sharing/mirror.py`): sources opened component by component with `O_NOFOLLOW`
  after the path policy resolved them, and the fd's kernel path checked again; files linked
  through `/proc/self/fd` of the inspected `O_PATH` fd and verified by inode; relative symlinks
  that stay inside the tree are recreated, all others skipped; FIFOs, sockets and devices
  skipped (never opened). Hard links only for regular files owned by the dashboard's user on
  the same filesystem; otherwise a copy (permission bits kept, at most 0755, no set-id), with
  the reason and size in the UI. A refresh builds `.<name>.new-*` beside the old tree and swaps
  by two renames; old trees are removed by unlinking names only. Startup removes leftover
  `.new-`/`.old-` trees and refreshes every mirror. Unlinking a hard link changes the
  source's link count and ctime, nothing else.
- **Limits per mirror**: 100 000 entries, 2 GiB copied by the fallback (hard links are free),
  depth 64; above them the share fails and suggests a mount.
- **Watcher**: polling every 2 s with a fingerprint of names, inodes, sizes and mtimes (no
  inotify dependency); a tree whose walk takes long is looked at at most every 20x walk time.
  The path policy is checked at every refresh; a share whose path is no longer allowed is
  taken down and marked failed.
- **Copy** shares are snapshotted once into `<state>/shares/<id>/payload/` (never hard-linked
  to the source) and placed from there; uploads (desktop drops) are moved there too. A copy is
  never refreshed.
- **Mount** shares reuse the runtimes' link embed per agent (terok: read-only mount at
  `/agentdash/links/<slot>`, project config change confirmed as for link embeds; fake: a
  symlink), placed at each agent's start. Switching mirror <-> mount is per share.
- **Bundles**: `<config>/bundles/<id>.yml` (`name`, `description`, `entries` of `path`, `mode`
  link|copy, `via` mirror|mount, `name`). Applying creates one share per entry (marked with the
  bundle); later edits of the bundle do not change existing shares; refused entries are
  reported, the rest applied. Presets name bundles in `bundles:`; the create dialog sends
  `bundles` in `AgentCreate` (not stored on the node); both apply at task level, and mounts
  that would need a confirmation are not made there (reported in `share.errors`).
- **Drops**: a bundle, desktop files or a dragged path/`file://` uri on the empty canvas share
  at the level in view (project, or the group in view), inside an open frame with that group,
  on a card with that agent or group; all open the `share` view. Because a browser never gives
  the host path of a dropped file, that view offers "link the original" with a path field
  (accepts pasted paths and `file://` URIs from file managers) or the path picker, or "upload
  a copy"; the old workspace embed stays reachable from there.
- **`anet files`** reads `<shared>/agents/<id>/files.json`, written by the host on every change.
- Tests prove the source-file promise on the fake runtime only; the read-only container mount
  itself was not checked (no live test was run).

### 11.8 Groups expand in place (WP-A2, after the fix pass)

Added by the user after trying the dashboard. Replaces the separate group view of section 11.2:
the hierarchy is one canvas, not a set of pages.

- **Expand.** Clicking a collapsed group card expands it where it stands: the card becomes a
  frame with the members inside, and the view zooms to it as it does now. The level above stays
  on the canvas around the frame, so zooming or panning out shows the group in its surroundings
  without any click to "go back up".
- **Nested.** A group inside an expanded group expands the same way, to any depth, and several
  groups can be open at once. With everything expanded the whole network and every connection
  is visible from the top level.
- **Collapse.** A control on the frame folds the group back into its card, as it looks today
  (stack of cards, member chips, port count). Collapsing a group also hides whatever was
  expanded inside it and remembers that for the next time. Which groups are expanded is kept
  per project across reloads.
- **Channels across the border.** An outer channel ends at a port marker on the frame border,
  labelled with the channel name, and continues inside from that marker to the members it is
  wired to, so a channel can be followed from its outer end to the receiving agents at a
  glance. Unwired ports keep their "no receiver" marking. On a collapsed group the channel ends
  at the card.
- **Editing works across levels in the one canvas.** Dragging a node into a frame moves it into
  that group, dragging it out over the border moves it out, and dropping it on another agent
  stacks them, all with the existing highlights. Channels are drawn from a port marker or
  between members; drawing straight from an outside agent to a member inside an expanded group
  creates the outer edge, the port and the inner edge in one step.
- **Room.** An expanded frame is sized to its members and must not cover its neighbours: the
  nodes around it give way while it is open and return when it closes. The stored positions of
  the neighbours do not change.
- Breadcrumbs remain only as a shortcut to zoom to an enclosing group; Escape collapses the
  innermost expanded group that holds the selection.

Decisions made in WP-A2:

- **Expanded groups** are kept in localStorage under `agentDashboard.canvas.expanded` as
  `{ <project>: [group ids] }`; the project key is `default` until the dashboard store holds a
  current project. A group inside a collapsed one stays in the set and reopens with its parent.
- **One canvas, React Flow sub-flows.** An open group is a frame node and its members are its
  React Flow children; members are placed relative to the group's displayed card position, so
  the frame opens where the card stood. The frame is the members' bounds plus padding (wide at
  the sides for the ports). Its body lets clicks and panning through; its title bar drags the
  group, selects it and holds the collapse button. A click on a frame's body selects the group.
- **Room** (`makeRoom` in `features/canvas/layout.ts`): open frames are placed first, then the
  other siblings, nearest first; a sibling that would lie under an open frame, or under a
  sibling that already moved, takes the nearest free spot. Without open frames nothing moves.
  Cards that overlap as stored (a fanned stack) are left as they are.
- **Positions.** A dragged node is stored where it is shown (relative to its scope), also when
  open frames had pushed it; a new or moved-in card takes the nearest spot clear of its
  siblings. Deviation: a node moved while frames are open keeps that spot when they close, so it
  may then stand apart from where room-making had put its neighbours.
- **Ports** sit on the side of the frame facing the outer end of their channel, ordered along
  that side like those ends (all four sides; the top side right of the title bar). An edge that
  ends at a port has no label of its own (the marker names the channel); its label and menu
  appear when the edge is selected. Edges are drawn above frames and below cards, and bend
  around cards in their way.
- **One-step connection** to a member inside an open group is composed by the canvas from
  `POST /api/edges` calls (outer edge first, then one port edge per border), mirroring
  `GraphState.connect`, which has no HTTP route; if a later call fails, the edges already made
  are deleted again. Drawing from a port marker to a member of a nested group, or to an agent
  outside, works the same way.
- Elevated agents carry a marker in the status row: a solid "manager" pill with a crown and a
  dashed "coordinator" pill with a radio tower.

### 11.9 Channel options (WP-C2, after WP-M and WP-A2)

Added by the user. A channel carries options, edited by selecting the channel on the canvas
(or in the Messages view) and stored as `Channel.options`:

- **Direction**: `both` (default) or `one_way`. A one-way channel delivers from the source end
  of each of its edges to the target end only; the receiving side cannot send or reply on it,
  and `anet` says so with the reason. The canvas draws an arrowhead at the receiving end, none
  on a two-way channel, and the direction can be flipped. Through a group port the direction
  continues along the inner edges.
- **Files**: whether messages on the channel may carry files (default on). `anet send <peer>
  --file <path>` attaches files from the sender's workspace; the host takes them without
  following symlinks, within a size limit per message (default 20 MB, a channel option), and
  puts them where only the recipients can read them: read-only under `/agentdash` for a terok
  task. A recipient copies what it needs into its workspace. Attachments are listed with the
  message in the chat and the Messages view. With the option off the send is refused with the
  reason. Text is not restricted by this option; it is about files and volume, not secrecy.
- **Paused**: the existing open/closed state, shown as an option. A paused channel keeps its
  edges and delivers nothing; senders are told.
- Options are changed by the user, and by an agent that holds `channels.manage` for a channel
  inside its scope (so by a manager). Channels opened by a coordinator or manager start with
  the defaults. `anet peers` shows for each peer whether the caller may send, receive and
  attach files, so agents do not find out by failing.
- `Channel.options` is an open record so that later options (for example per-channel limits)
  need no migration.

Direction rule (decided in WP-C2, implemented in `GraphState.recipients_from`):

- On a one-way channel every edge carries messages from its `a` end (where it was drawn from)
  to its `b` end only. What a sender reaches is found by following edges from `a` to `b`
  starting at the sender's own ends: arriving at a group end continues inside from that group's
  port along the inner edges that start at the port, so every member wired from it receives;
  arriving at a port continues outside from the group's outer end. Flow never passes through an
  agent (`A -> B -> C` lets A reach B and B reach C, not A reach C).
- A channel's direction is the set of its edges' directions. Edges that disagree are allowed:
  each gives its own direction, so `A -> B` plus `B -> A` is two-way between A and B. On a
  one-way channel `A -> B` and `B -> A` are two different edges (deduplication is ordered).
- Flipping swaps `a` and `b` of every edge of the channel, in every scope.
- An inner edge `member -> port` sends out of the group, `port -> member` receives into it. A
  member that only receives (`port -> m1`) reaches nobody, also not the other members.
- An unwired group end of a dynamic channel addresses every agent inside (section 3): on a
  one-way channel they all receive when the group is the `b` end, and all may send when it is the
  `a` end.
- Replies are ordinary sends: a reply back along a one-way channel is refused, and the refusal
  names the channel the original came on. The user sending on a channel reaches every member
  (the user is not on the channel); a broadcast uses no channel and is unaffected.
- Rewiring keeps each flow's direction: moving a node into or out of a group, stacking and
  dissolving replace an end by the group or the port in the same position (`a` stays `a`),
  dissolving joins outer and inner ends only along flows that went through the port, and
  `connect(a, b)` (coordinators, the one-step connection) runs from `a` to `b` through ports.
- A coordinator or manager does not open a dynamic channel around a channel the user made
  one-way or paused toward the target; it gets the refusal instead. Channels it opens start
  two-way with the default options.

Decisions made in WP-C2:

- **Storage.** `ChannelOptions` (`direction` `both|one_way`, `files` true, `max_file_mb` 20,
  `paused` false; extra keys kept) is part of the channel's stored JSON, so it needed no table
  migration; a stored `open: false` migrates to `paused: true` when read, and `open` stays as a
  mirror of `not paused` for older readers. `PATCH /api/channels/{id}` takes `options` (partial)
  and `flip: true`; agents use `anet ctl channels.configure` (capability `channels.manage`, every
  end and group of the channel in the caller's scope).
- **Refusals** say why and what to do instead (another channel, `anet send user`, ask the user
  to flip, resume or allow files). `state.json` lists per channel `direction`, `paused`, `files`,
  `max_file_mb` and per member `send`/`receive`; per peer `send`, `receive`, `files`, and
  `files.workspace`. `anet peers` prints them.
- **`--file` changed meaning.** It used to read the message text from a file; that is now
  `--text-file` (the presets and skills were updated). `--file PATH` attaches; a message may
  have files and no text.
- **Taking files.** `anet` copies each file (regular files only, opened `O_NOFOLLOW`, inside the
  workspace named in `state.json`) to `outbox/files/<entry id>/<name>` and lists the names in
  `args.files`. The host never reads a path the agent names: it opens `files/<entry id>/` below
  the outbox fd without following links, each file `O_NOFOLLOW | O_NONBLOCK`, checks with
  `fstat` on the descriptor that it is regular and copies it from that descriptor with the
  channel's limit (total per message) enforced while copying, so a file swapped or grown after
  the check is caught. Names must be plain (no `/`, no leading dot, at most 20 files). The
  staged folder is removed after every entry, accepted or not, and stale ones after 10 min.
- **Where files live.** The host copy is `<state>/attachments/<message id>/<index>` (named by
  position, never by an agent's name); the user opens it at `GET /api/messages/{id}/files/{i}`
  (images and PDF inline, text as `text/plain`, everything else as a download; `nosniff` and
  `CSP: sandbox`). Each agent recipient gets a hard link (a copy across file systems) at
  `<shared>/agents/<id>/files/<message id>-<token>/<name>` in the folder
  `SharedFolders.for_agent()` gives it, read-only for the agent (`/agentdash/...` in terok). The
  `files/` folder is `0711` and the token random, so an agent cannot list or guess another's
  files; that holds where the container user is not the folder's owner (rootless podman without
  `keep-id`), and is only obscurity on a local runtime. The inbox entry carries
  `files: [{name, size, path}]`; `anet read` prints the paths.
- **Cleanup and cap.** A deleted agent's links go with it (`node.deleted`); a message's files go
  when the message is gone (`sweep` at startup and after `project.deleted`). The host copies are
  capped at 2 GB in total (`AGENT_DASHBOARD_ATTACHMENTS_CAP` in bytes): the oldest messages'
  files expire first (names stay listed, marked `expired`), and a message larger than the cap
  is refused. Messages without a channel (to the user, a broadcast answer) allow 20 MB.
- **Canvas.** Selecting a channel's edge shows its options under the label (two-way/one-way,
  flip, files and limit, paused). A one-way edge has an arrowhead at its `b` end, also on edges
  that end at a port marker (which carry no label), and the label has an arrow along the flow; a
  paused edge is faint and dotted, a channel without files shows a crossed-file mark.

### 11.10 Repositories and the RepoController (WP-R, after the small package)

Added by the user: "we need a RepoController (it can fetch updates and publish github or even
gitlab repos and provide them to agents in the same hierarchy level, it can also rebase and
delegate merge conflicts to subagents) - it usually gets push requests from the reviewer or
user."

Two parts: a **repos feature** on the host, which owns every contact with a forge, and a
**RepoController preset**, an agent that operates the repos of its level. Repos work without a
RepoController (the user can fetch and publish from the UI); the agent automates it.

**Why the host does the git transport.** terok credentials are per project, not per task, so a
forge token inside the RepoController's container would be usable by every agent of the project.
Therefore no agent ever holds a forge credential. The dashboard runs `git fetch`, `git push`
and the GitLab CI reads (`anet repo ci`)
on the host as the user, with whatever access `git` on this machine already has (SSH keys,
credential helpers). The dashboard stores no credential. Agents ask through `anet`.

**Repo.** Fields: `id`, `project_id`, `name` (slug, unique in the project), `url`,
`default_branch`, `level` (a group id, or null for the top level of the project),
`protected` (branch globs marked in a publish request; default: the default branch),
`status` (`cloning`, `ready`, `error`), `error`, `last_fetch_at`. Only the user adds, removes
and edits repos (HTTP API and UI); no `anet` command does.

**Where agents find a repo.** The host keeps one bare mirror per repo inside the project's
read-only shared folder: `<state>/projects/<id>/shared/repos/<name>.git`, which a terok task
sees at `/agentdash/repos/<name>.git`. An agent clones from that path and gets updates with
`git fetch`. An agent sees the repos of its own level and of every level above it (the same
rule as file shares, and with the same known limit: one mount per project, so the level is
enforced in `anet repo list`, not by the filesystem).

**Refs in the mirror.** Upstream branches and tags are kept under their own names
(`refs/heads/<branch>`), so a clone looks normal. Work handed in by agents lives under
`refs/heads/agents/<agent-slug>/<branch>`. A fetch from upstream never touches `agents/*`.

**Handing work in.** Agents cannot write to the mirror (read-only mount, and containers cannot
reach each other). `anet repo submit <repo> [<branch>]`, run inside a clone, makes a
`git bundle` of the commits the mirror does not have, puts it in the agent's mailbox and asks
the host to take it. The host reads the bundle with the safe file routines (never following a
link), checks the size (200 MB limit) and fetches it into `agents/<agent-slug>/<branch>` with
object checking on. Every agent that sees the repo may submit. A submit to an existing ref of
the same agent overwrites it (a rebase is normal); another agent's ref is never overwritten.

**`anet repo` commands.**

| Command | Needs | Does |
|---|---|---|
| `anet repo list` | nothing | repos visible to the caller (with `repos.manage` also those whose forge it reaches), whether it manages each or reaches its forge only: name, clone path, default branch, last fetch, agent branches |
| `anet repo submit <repo> [<branch>]` | nothing | hands the branch in (above); prints the ref |
| `anet repo fetch <repo>` | `repos.manage` | host fetches from the forge into the mirror |
| `anet repo publish <repo> <branch> [--to <target>] [--force]` | `repos.publish` | asks the host to push a branch of the mirror to the forge; answers `published` or `waiting for the user` |
| `anet repo drop <repo> <branch>` | `repos.manage` | deletes an `agents/*` ref in the mirror |
| `anet repo ci <repo> [--mr N \| --branch B] [--project P]` | `repos.manage` | host reads the failed jobs of the current CI runs with the user's token through the forge interface (`repos/forges/`: GitLab pipelines, GitHub Actions; `repos/ci.py` picks targets and writes the report) and puts `summary.json` and the logs into the caller's shared folder; without `--mr`/`--pr`/`--branch` the default branch and every open change (like `gitlabJobs`; on GitHub only the fork's own pull requests when reading an upstream); the project is `Repo.ci_project` (a fork's upstream, set by the user) or the URL's; merge or pull requests are read in `Repo.change_project` when set; `--project` names one project for both |

**CI fix works through Workers (2026-12-07).** The `ci-fix` preset holds `repos.manage`,
`tasks.spawn` and `channels.manage` and `spawns: [worker]`: the starting value of the agent's
`options.spawns` (null means any), which limits the presets it may create with `tasks.spawn`
(`ControlDenied` otherwise). CI fix reads CI and finds the
causes, briefs one Worker per independent fix (logs folder, cause, rules, validation, hand-in),
wires each Worker to the Reviewer with `channels.connect`, and hands the approved branches to the
RepoController. It never publishes while it can reach one; a Reviewer connected to the
RepoController hands them over itself. Only without a RepoController does it publish what the
Reviewer approved. It never creates more CI fix agents.

**Capability `repos.manage`.** A plain capability with two reaches (2026-12-11, the user: "it
should only be able to read and write the github/gitlab side"). The forge side covers every repo
of the caller's project, wherever the caller sits (`RepoService.reaches`): `repos.fetch`,
`repos.ci`, `repos.pr_show`, and with their own options `repos.publish` and the pull request
requests, each still waiting for the user's approval. What changes what other agents have in the
dashboard keeps the level rule, the repos of the caller's level and below
(`RepoService.manages`): `repos.drop`, `repos.bundle`, `repos.share`/`unshare`. Before, all of it
went by the level rule, which refused a task's lead (inside the task's group) the CI of a
project-level repo. The manager role does not bring it: publishing leaves the machine, so it is given on
purpose. The `repo-controller` preset holds it.

**Publishing rules (enforced on the host, not by instructions).**

- Every publish request from an agent becomes a pending request and
  an attention item. The user sees repo, source ref, target branch, the commit subjects (up to
  20) whether it is forced and whether the target is protected, and approves or rejects. No setting
  skips this (changed by the user, 2026-12-10: `publish: auto` let pushes out without asking,
  which nobody saw from the capability).
- A push goes only to the repo's own `url`. No tags, no deleting of remote branches.
- `--force` means `--force-with-lease` against the commit the mirror last saw for the target.
  A plain push that is not a fast-forward fails with a message that says to fetch and rebase.
- The requester gets the outcome (published, rejected, failed with the reason) as a message.
- A publish started by the user in the UI needs no approval.

**How the host runs git.** Fixed argument lists, never a shell. `GIT_TERMINAL_PROMPT=0` and
SSH in batch mode, so a missing credential fails with a clear message instead of hanging.
Hooks off (`core.hooksPath=/dev/null`), `protocol.ext.allow=never`, `protocol.fd.allow=never`,
`transfer.fsckObjects=true`, `gc.auto=0`, timeouts. A repo URL must be `https://`, `ssh://`,
`git@host:path`, `file://` or an absolute path, and never starts with `-`. Branch names pass
`git check-ref-format`.

**HTTP API (the contract between backend and frontend).**

| Method and path | Body | Answer |
|---|---|---|
| `GET /api/repos?project=<id>` | | `Repo[]` |
| `POST /api/repos` | `{project_id, url, name?, default_branch?, level?, protected?}` | `Repo` with `status: cloning`; the clone runs in the background |
| `PATCH /api/repos/{id}` | `{default_branch?, level?, protected?}` | `Repo` |
| `DELETE /api/repos/{id}` | | 204; removes the mirror |
| `GET /api/repos/{id}/branches` | | `{upstream: Branch[], agents: Branch[]}` |
| `POST /api/repos/{id}/fetch` | | `Repo` |
| `POST /api/repos/{id}/publish` | `{branch, target?, force?}` | `PublishRequest` (already `published` or `failed`) |
| `GET /api/repos/requests?project=<id>` | | `PublishRequest[]`, newest first |
| `POST /api/repos/requests/{id}/approve` | | `PublishRequest` |
| `POST /api/repos/requests/{id}/reject` | | `PublishRequest` |

`Branch`: `{ref, name, agent (id or null), sha, subject, at}`. `PublishRequest`: `{id, repo_id,
requested_by (agent id or null for the user), source, target, force, commits: [{sha, subject}],
status (pending | published | rejected | failed), error, output, created_at}`; `output` holds
the lines the forge printed on push (GitHub and GitLab print the link for opening a pull or
merge request there). The WebSocket sends `repos.changed` with the project id after every
change.

**RepoController preset** (`repo-controller`, shown as "RepoController"; capability
`repos.manage`; skills `network-messaging`, `repo-workflow`, `repo-control`).

- Keeps the repos of its level current (`anet repo fetch`) and tells the level when a default
  branch moved.
- Takes push requests from a reviewer or from the user. A request from any other agent goes to
  the reviewer first when the level has one.
- Before publishing: rebases the branch onto the current target in its own clone. It resolves
  small conflicts itself and hands larger ones to subagents (its harness's own subagents, one
  per conflicting area, with the two sides and the intent of each), or sends the branch back to
  its author. After a conflict was resolved it asks the reviewer to look again before
  publishing.
- Never merges, never publishes to a protected branch on its own, never changes history that is
  already on the forge without `--force` and a stated reason.

**Skills.** `repo-workflow` (for every coding preset: where the repos are, clone, branch,
submit, whom to ask for publishing) and `repo-control` (for the RepoController: the commands
above and the rules). The reviewer's instructions gain one line: when work passes and a
RepoController is connected, send it the push request (repo, ref, target, verdict).

**Dashboard.** A Repos view (repos of the project by level: add by URL, fetch, publish a
branch, protected branches, pending requests with Approve and Reject, last
results), the same list as an inspector tab on agents that hold `repos.manage`, and Approve and
Reject on the attention item of a publish request.

**Sharing a repo as a file share or bundle (added by the user: "A repoController can put repos
in shared filesystems at any hierarchy level (as a file or bundle)", then narrowed, see
below).** `Repo.level` stays the repo's home:
where it is managed and seen by default. On top of it a repo can be shared at any other level
of the same project, by the user or by an agent holding `repos.manage` for that repo.

- `RepoShare`: `{id, repo_id, level: {kind: project | group | agent, id}, form, ref, name,
  created_by (agent id or null)}`. `Repo` carries its `shares`.
- Two forms. `mirror`: the agents of that level see the bare repo in `anet repo list` and may
  clone it and submit. `checkout`: a read-only working tree of `ref` (default: the default
  branch) appears among the level's shared files, at `/agentdash/links/<level>/<name>`, and is
  listed by `anet files` like any file share. The host writes it from the mirror, replaces it
  after a fetch or submit moved the ref, and never follows a link inside it. 2 GiB limit.
- **An agent shares only at its own level** (corrected by the user: "not at any hierarchy
  level but for its own hierarchy level"), and only repos whose home is that level. The user
  can share a repo at any level from the dashboard.
- **Existing infrastructure, not a second one** (the user: "so this allows us to use existing
  infrastructure"). Repo shares are entries of the sharing service: they show in the Files
  view, in the Read-only tab, in `anet files` and in the bundle palette like every other share.
- **As part of a file bundle.** A bundle entry may name a repo instead of a host path:
  `{repo: <name>, as: mirror | checkout, ref?, name?}`. Placing the bundle at a level creates
  the repo shares there; in a project without a repo of that name the entry is skipped and the
  result says so. An agent can put a repo into a bundle, but only into bundles made this way
  (marked `managed_by: repos`); bundles the user wrote are never changed by an agent.
- Commands (`repos.manage`): `anet repo share <repo> [--as mirror|checkout] [--ref <branch>]
  [--name <folder>]` (always the caller's own level), `anet repo unshare <repo> [--name
  <folder>]`, `anet repo bundle <bundle> <repo> [--as ...]
  [--ref ...]`. `anet repo list` shows the shares.
- HTTP: `POST /api/repos/{id}/shares` with `{level: {kind, id}, form, ref?, name?}` answers
  `RepoShare`; `DELETE /api/repos/shares/{share_id}` answers 204.

**Handing over down the hierarchy (added by the user, 2026-12-05: "make it possible for
managers to hand over bundles or repos (+ the repocontroller)").** Widens "an agent shares
only at its own level" downwards, never upwards:

- `--at <group|agent>` on `anet repo share` and `anet repo unshare` names the caller's own
  level (its group, or nothing) or a node in its scope (siblings and what is inside sibling
  groups). Anything else is refused (`RepoShares.level_at`).
- Who: an agent holding `repos.manage` for the repo, at or below the repo's home; or a
  manager, for any repo it sees (`RepoService.hand_over_refusal`). Coordinators and plain
  agents do not. `repos.share`/`repos.unshare` therefore need no single capability; the
  operation's `available` predicate keeps them out of `control.list` and the instructions of
  agents that cannot use them.
- `anet bundle list` and `anet bundle place <bundle> [--at ...]` (operations `bundles.list`,
  `bundles.place`): a manager places any bundle, a `repos.manage` holder only bundles marked
  `managed_by: repos`. Each entry is checked: repo entries by the rule above, host paths only
  for managers and never as a mount (that changes the terok project's config, which only the
  user confirms). Refused entries are reported, the rest placed.

**Decisions made in WP-R1 (backend).**

- Event `repos.changed` carries `{project_id}`.
- `Branch.name` is the name below `refs/heads/` (`main`, `agents/<slug>/<branch>`); the publish
  body's `branch` is that name (a leading `refs/heads/` is accepted). Default `target`: the name
  without `agents/<slug>/`. A target may not start with `agents/`.
- `<agent-slug>` is the agent's name made lowercase-and-dashes; when another agent already uses
  it in that repo it gets `-<first 8 characters of the id>`. The slug of an agent in a repo never
  changes (table `repo_agents`), so `Branch.agent` is exact.
- `PublishRequest` has four more fields: `sha` (the commit pushed; fixed when the request is made,
  so the user approves exactly what was listed), `reason`, `attention` (the attention item of a
  pending request) and `decided_at`. `output` is a string ("" when nothing). `source` is the full
  ref. The attention item has the new kind `publish`, its agent is the requester.
- `Repo` also carries `shares: RepoShare[]`. `RepoPatch.level`: absent leaves it, `null` moves
  the repo to the top level. `protected` not given at creation: the default branch (also when it
  is detected from the remote's HEAD; an empty remote gives `main`).
- Fetch failures do not raise: `POST /fetch` answers the `Repo` with `error` set (status stays
  `ready`); a repo in `error` (failed clone) is cloned again by `POST /fetch`. HTTP 409 for a repo
  that is not ready, a duplicate name, or a request that is no longer pending; 400 for invalid
  URLs, names and branches.
- Mirror refs: a fetch writes `refs/upstream/heads|tags/*` with `--prune` and copies them to
  `refs/heads|tags/*`; upstream branches named `agents/...` are not copied. The lease of `--force`
  is `refs/upstream/heads/<target>`.
- `anet repo publish --force` needs `--reason`.
- `anet repo submit` passes the bundle like an attachment (`outbox/files/<entry id>/repo.bundle`,
  named in the control arguments); the host reads it with `safefs.read_file` (200 MB limit) and
  removes the staged folder. When the mirror already has the commit, no bundle is sent.
- Notes to agents (outcome of a publish request; "X submitted branch Y" to the agents holding
  `repos.manage` for that repo) are direct messages from the user's side, prefixed `[repos]`.
- Repo shares are sharing entries with `source_kind: repo` (mode `mirror`; the sharing service
  hard-links a source the host writes and applies no path policy to it; `ShareCreate` refuses
  `repo`, and such a share cannot change its mode). Checkout: `git archive` into
  `<state>/repo-checkouts/<share id>/tree`, swapped in when the ref moved. Mirror form: the bare
  mirror is hard-linked to `links/<level>/<name>` (default name `<repo>.git`), and the repo is
  listed by `anet repo list` for the agents of that level with the canonical clone path. The
  `RepoShare.id` is the sharing entry's id; deleting it through `/api/shares/{id}` removes the
  repo share too. `RepoShare` also has `path` (below the shared folder) and `sha` (checkout).
  Bundle entries: `{repo, as, ref, name}`; `BundleBody.managed_by: "repos" | null`.
- Control operations: `repos.list`, `repos.submit` (no capability), `repos.fetch`,
  `repos.publish`, `repos.drop`, `repos.share`, `repos.unshare`, `repos.bundle` (`repos.manage`).

**Not in this package.** Opening pull or merge requests (built later, 11.16), tags, submodules, more than one remote per repo, and using terok's own git
gate (it holds exactly one repo per terok project; the mirror folder holds any number and is
independent of the runtime).

### 11.11 Models and effort (WP-N)

An agent has `agent_cli` (the vendor), `model`, a **thinking level** `thinking` and the
`effort` it runs with; null model or thinking level is the CLI's default. Presets may name
`agent_cli`, `model` and `thinking` in `preset.yml` (an older `effort` is read as `thinking`).

**Thinking level** (`domain/thinking.py`): one scale for every vendor, `low`, `medium`, `high`,
`xhigh`, `max`. It belongs to the agent, not to the vendor: a planner on `xhigh` stays on `xhigh`
when it moves from Claude Opus to Codex Astra. `effort`, what the CLI is sent, is the model's own
stage that fits the level (`modelcatalog/thinking.py`: the stage of the same name, else the
nearest on the order none < minimal < low < medium < high < xhigh < max < ultra, ties to the
lower; unknown stage names by relative height; a model without stages gets none). At start the
session picks the stage again from the stages the model reports (`TerokSession._fit_thinking`),
so a model the catalogue does not know yet (an OpenCode DeepSeek variant) gets one at once. One
agent may also pick a stage outside the scale (Codex `ultra`); on a model without it, it takes
the nearest level (`max`).

**Inheritance** (`settings/inherit.py`): provider and model, and the thinking level, each come
from the nearest source that sets them: the enclosing groups (`GroupNode.agent_cli`, `model`,
`thinking`), the project (`SettingsOverrides`), the dashboard (`Settings`). An agent with
`model_inherited` / `thinking_inherited` follows them; setting a value by hand makes it its own,
`*_inherited: true` follows again. The stored values are rewritten (`reapply`) after a change of
the dashboard or project settings, a group, a move, stack or paste, and after a session reported
its model's stages; a live session takes them at its next start. Presets that name no provider
and model (no level) give inheriting agents. Agents stored before inherit what they already ran
with (`settle`, at startup and after a restore).

**How they reach the CLI.** Over ACP session config options (`runtime/terok/model_config.py`),
found by category (`model`, `thought_level`), else by id (`model`; `effort`,
`reasoning_effort`). Python `acp` 0.12.1 has `config_options` on `session/new`, `resume` and
`load`, `set_config_option`, `config_option_update`, and no `set_session_model`.

- Claude (claude-agent-acp 0.110, source read): options `model` and `effort`; it advertises
  `sessionCapabilities.options`, so both go as `configOptions` of the setup request, model first.
  A model value may be an alias (`opus`) or an unlisted id: the CLI decides. An effort the model
  lacks is skipped by the adapter; the session then writes an error line to the transcript.
- Codex (codex-acp 0.16 source on disk, not run; `terok-codex-acp` was not inspected): options
  `model` and `reasoning_effort`; setup requests ignore `configOptions`, so the session sets
  them with `session/set_config_option` once it opened. **Unverified against a live Codex.**
- Fake runtime: `FakeSession.model`/`effort` hold what it started with, `model_changes` the
  live switches.

**Running agents.** `PATCH /api/nodes/{id}` stores the values; the inspector then calls
`POST /api/agents/{id}/model/apply`, which calls `AgentSession.set_model` (a
`set_config_option` per changed value; back to the CLI default only where the adapter offers a
`default` value, i.e. Claude). `applied: false` means "applies at the next start" (no live
session, another vendor, or the adapter refused). A vendor change always waits for a restart.

**Plan mode** (`AgentOptions.plan_mode`, `planmode/`): every start of the agent, new or
resumed session, begins in its CLI's own plan mode. It is the agent's or its preset's
(`plan_mode` in `preset.yml`); groups, project and dashboard have no default for it. The session
selects the `select` option that offers `plan` (`model_config.plan_option`): Codex
`collaboration_mode` (codex-acp 2.13 source read; not its approval `mode`), Claude and OpenCode
`mode`; else a session mode `plan`. A CLI that offers none fails the start: an agent meant to
plan never runs without it. An unrestricted Claude agent goes to `bypassPermissions` first, so
leaving plan mode returns there. `POST /api/agents/{id}/plan/apply` enters or leaves it in the
running session (the inspector calls it after a save). Claude API: each turn is its own
`claude --print` process, so `--permission-mode plan` is passed until the user approves
`ExitPlanMode`. Slash commands the CLI offers (`/plan` of Codex) work besides and change only
the running session.

**Catalogue** (`modelcatalog/`, `GET /api/models`): per vendor its models `{id, label, efforts,
source}` and `default_efforts` (the stages while the model is the CLI default). Merged in order,
later wins per model id: `modelcatalog/builtin.yml`, `<config>/models.yml` (same schema), and
`<state>/models-learned.json`, which every session start and live switch fills from the
session's model option (the model list) and effort option (the stages of the model it runs).
The UI always adds "CLI default" and "Other…" (free text).

- Built-in Claude: the aliases `fable`, `opus`, `sonnet` (`claude --help`) and `haiku` (adapter
  `MODEL_FAMILY_ALIASES`), each with low, medium, high, xhigh, max (SDK `EffortLevel`,
  `claude --help`). No concrete ids: the sources name none. Which levels each model really takes
  is unverified until a session reports it.
- Built-in Codex: the picker models of the host Codex CLI 0.172.0 (`~/.codex/models_cache.json`,
  visibility `list`, fetched 2026-11-30) with their supported reasoning levels. The Codex in a
  container may list others; its first start corrects the list.

### 11.12 Copy, cut and paste (WP-K)

Added by the user: Ctrl+C, Ctrl+X and Ctrl+V (Cmd on a Mac) act on agents and groups.

- **Keys.** With agents or groups selected on the canvas, Ctrl+C copies and Ctrl+X cuts them; a
  cut node stays in place, drawn dimmed, until it is pasted, and Escape cancels the cut. Ctrl+V
  pastes at the pointer into the level under it (the top level, or the open frame the pointer is
  over; over a card, that card's level). Without the pointer over the canvas a paste goes to the
  originals' level: copies 40 px beside them, a cut stays where it is. The keys are ignored while
  the focus is in an input, textarea, select or editable element, while an overlay is open, and
  while text is selected anywhere on the page, so text copy and paste keep working. The node
  actions in the inspector offer Copy, Cut and Paste too (Paste into a group goes to its first
  free slot, on an agent next to it).
- **Several nodes** (2026-12-11). Shift + drag over the canvas draws a box (a dashed accent
  outline, no fill to speak of) and selects every agent and group card it touches, partly
  covered ones included; an open group's frame is selected only through its title bar, ports,
  subagents and edges never. Shift+click adds a card or takes it out; a plain drag on the empty
  canvas still pans. No box stays after the mouse is released (React Flow's selection rectangle is
  hidden): the cards show their selection and drag together. While more than one node is
  selected, a bar on the canvas offers Copy, Cut and Delete. Delete or Backspace deletes them all
  after one confirmation that names the agents and the groups with what is inside them; a node
  inside another selected group goes with it (`deletionRoots` in `features/canvas/selection.ts`),
  then each goes through `DELETE /api/nodes/{id}` like a single delete. Escape clears the
  selection. The selected ids live in `useCanvas.picked` beside the inspector's node, so a
  network refresh keeps them; the inspector shows the last clicked node or nothing.
- **Clipboard** (`features/canvas/clipboard.ts`): node ids, their project, the mode and the names,
  kept in localStorage under `agentDashboard.canvas.clipboard`, so a copy survives a project switch
  and a reload. A copy stays after pasting (paste again for more copies); a cut is cleared by its
  paste.
- **One call**, `POST /api/nodes/paste {nodes, mode, project, parent, position}`, in one graph
  mutation: a group arrives whole or not at all, and anything the graph refuses comes back as a
  400 with nothing created. Nodes inside another listed group come with that group. `position` is
  the top-left of the pasted nodes; their relative positions are kept.
- **A copy is a new agent** with the original's preset, role instructions, runtime and options,
  CLI, model, effort, unrestricted, options, capabilities, skills and bridge offers
  (`COPIED_AGENT_FIELDS` in `graph/core.py`), with no bridge open, and none of its session, transcript, runtime
  reference, state, error, messages or attention items: it starts as a fresh, not-started agent.
  It also gets the original's setup (11.19): its setup files and its task and group shares; a
  copied group keeps its provider, model and thinking level.
  A pasted root keeps its name when the name is free at the target level, else gets the first
  free number (`Worker` -> `Worker 2`); members inside a copied group keep their names.
- **A copied group** brings its members and nested groups, and every edge inside them; between
  pasted roots, the edges joining two of them. A channel is copied (new id, same kind, options
  and name, the name made free in the project) only with edges whose two ends are in the copy;
  a port whose outer edge was not copied disappears with its inner edges (`cleanup`).
  Cross-project channels are never copied.
- **Across projects.** A copy can be pasted in any project; inside its own project an agent keeps
  its runtime, in another it takes that project's runtime (runtime options dropped). A cut is pasted only in its own project:
  elsewhere the canvas says so and nothing changes.
- **A cut paste moves the originals** (same ids, sessions and transcripts) with `GraphState.move`,
  the mover of drags into and out of groups, so channels are kept and rewired as by a drag, and a
  group left with one member dissolves as it does there.

## 12. Working rules

- Tests: `pytest` for the backend, `vitest` for the frontend, and `make check` runs both plus the
  linters. Every package ships tests that run against `FakeRuntime`.
- Several agents work in this folder at the same time. Edit only the paths your package owns
  (section 10). If you need a change in someone else's path, make the smallest possible edit and
  name it in your hand-back. Test and type errors in files you do not own are someone else's
  work in progress: report them, do not fix them.
- No git in this folder (section 2).
- Live terok: only in the dedicated project `agent-dashboard-test`. Never create, start, stop,
  delete or modify tasks of the projects `new` and `new-compute`, and never write into their
  directories. Live tests are opt-in through `AGENT_DASHBOARD_LIVE=1` and clean up their tasks.
- Do not push anything anywhere, and do not touch files outside this folder apart from the app's
  own state directories and the live test project.

### 11.13 Restart by managers and coordinators; fading dynamic channels (2026-12-05)

Added by the user: "make it possible for managers and coordinators to restart them", and
"connections from nodes with broadcasting and message channel capabilities should only be
visible temporarily on the dashboard, like 30secs after a message to either side ... Direct
channels should remain visible".

- `tasks.restart {agent, reason?, force?}`: no capability; available to managers,
  coordinators and `tasks.spawn` holders (`Operation.available`). Bounded by `check_target`
  like start/stop. Runs stop + start in the background (the session resumes, MCP servers such
  as the rosi/hal bridges reconnect, a container marked for new mounts is recreated), then
  tells the agent who restarted it and why. An agent that is `working` or `starting` is
  refused unless `force`. A restart changes no node, edge or option, so it is not one of the
  coordinator's forbidden network changes.
- Canvas: a `dynamic` channel is drawn only for 30 s after the latest message on it
  (`DYNAMIC_VISIBLE_MS`, from the messages store), or while it, one of its agent ends or its
  opener is selected. `static` (drawn) channels always show. The channel itself stays; only
  the line is hidden.

### 11.14 Token economy (2026-12-09)

Added by the user after measuring a day of dashboard use: most tokens are contexts re-read on
every model call, so cost grows with context length × calls × agents. Four rules:

- **Ranks** (`domain/ranks.py`): worker < mid-level < top-level < user, the highest
  tier given by `options.rank` (set in the settings or by the preset at creation), the role
  options and the capabilities; without `options.rank` the name counts too. Managers are always
  top, coordinators at least mid-level.
- **Context cap**: every agent is compacted at a turn end once its reported context reaches
  the `autocompact_tokens` setting of its project (11.15; 200 000 by default), whatever its own auto-compaction settings say. The
  per-agent threshold still applies below that. Compaction stays at turn ends (section 5).
- **Digests**: mid- and top-level agents get messages from their own rank or below at most once
  per 10 minutes (`DIGEST_INTERVAL_S`), batched into one nudge; the first after a quiet period
  and anything from the user or a higher rank arrive at once and carry the held ones along.
  `anet wait` and `anet inbox` still read the inbox directly.
- **Fan-out** (`sessions/fanout.py`), soft: subagents (Agent tool) and `tasks.spawn` need a
  request from the user or a higher rank, recognised by keywords (subagents, fan out, in
  parallel, spawn workers, split the work); a request holds for an hour. Top-level agents'
  `tasks.spawn` and agents whose options list what they `spawns` (CI fix → Worker) are exempt. An
  unrequested fan-out raises an attention item of kind `fanout` (at most hourly per agent);
  `tasks.spawn` also returns a `fanout` note. Nothing is refused.
- **Short messages**: every agent's instructions carry a "Token budget" section (dense
  `key: value` messages under 1 200 characters, files for long material, its rank, the digest
  and cap), the nudge preamble is shorter, and `anet send` prints a note for longer messages to
  agents.

### 11.15 Dashboard-wide settings and backups (2026-12-10)

**Settings** (`settings/`, `domain/settings.py`): one row of dashboard-wide values
(`GET/PUT /api/settings`), falling back to `config.yml` until saved. A project stores only its
overrides (`settings` in `POST`/`PATCH /api/projects`; null inherits), and its view carries
`effective_settings`. Provider, model and effort are overridden together, since a model belongs to
its provider. A preset that names any of the three keeps its own.

**Backups** (`backup/`): `GET /api/backups`, `GET /api/backups/job`,
`POST /api/backups/inspect|export|import`, `DELETE /api/backups/{name}`. Decisions:

- Scope follows where it is started: the dashboard settings cover all projects, the project
  settings all nodes of that project. Four sections can be chosen: graph and chats (on), prior
  messages and workspaces (off).
- Chats are only session ids. The conversation itself stays in the CLI's session files, which
  the dashboard does not read (they share a mount with the sign-ins).
- The file is a ZIP with one JSONL member per table and one tar member per directory, so links,
  modes and times survive. Its manifest is written last.
- Exports read through their own SQLite connection, so they see one state while agents work.
- A restore first writes an automatic backup of what it replaces (always with the history, and
  with workspaces when those are restored), holds the project's agents, replaces the rows in one
  transaction and then the files. Workspaces are unpacked next to the old content and swapped in,
  never following a link an agent planted (7.1).
- Containers are not part of a backup. An agent that still has one keeps it; otherwise its next
  start creates one and fills the workspace before the session opens.

**Edge colours by use (2026-12-10).** Each drawn edge is coloured by the messages that went over
it: thin grey for none yet, then one orange that gets steadily stronger and a thicker line. One hue
with lightness in one direction keeps its order with every colour blindness (tested with simulated
colour vision), and the width says the same without colour. Clicking an edge shows its number;
"Reset message counter" in the project settings (`DELETE /api/projects/{id}/traffic`) starts at 0
again and deletes no message. The scale covers 1
to 10 messages and grows with the busiest edge of the project. The host counts a message once on
every edge of its shortest way from the sender to its recipients (`GraphState.edges_between`,
`messaging/traffic.py`, table `edge_traffic`) and publishes `traffic` after each; the canvas then
colours every edge of the project again (`canvas/heat.ts`). Dynamic channels, broadcasts without a
channel and messages from or to the user do not count. Messages from before are counted once, at the
first start. A deleted edge loses its count, and one drawn again starts grey.

### 11.16 Pull and merge requests (2026-12-10)

Agents with `repos.manage` and the matching option ask the host to write on the forge;
`repos/changes.py` keeps the requests, `repos/forges/` sends them.

| `anet` command | Needs | Does |
|---|---|---|
| `anet repo pr show <repo> [N]` | `repos.manage` | reads one, or lists the open ones |
| `anet repo pr open <repo> <branch> --title T [--to B] [--body-file F] [--draft]` | `repos.pr` | opens one from a published branch |
| `anet repo pr edit <repo> N [--title T] [--body-file F] [--to B]` | `repos.pr` | changes title, text or target |
| `anet repo pr close <repo> N` | `repos.close` | closes it without merging; refused once it is no longer open |
| `anet repo add <url>`, `anet repo set <repo> …`, `anet repo remove <repo>` | `repos.configure` | edit the repo entries as the Repos view does; a path or `file://` URL is refused |
| `anet repo pr comment <repo> N --body-file F` | `repos.comment` | |
| `anet repo pr approve <repo> N [--body T]` | `repos.approve` | |
| `anet repo pr automerge <repo> N [--method M]` | `repos.automerge` | merges once checks pass, at once if they have |
| `anet repo pr merge <repo> N [--method M]` | `repos.merge` | |

- **Every write waits for the user**, like every push: an attention item
  of kind `change` shows account, project, branches and the full text (for an edit, the old one
  too). Nothing is sent before, and exactly that is sent after.
- The request keeps the head commit, title, text and target it was made for. On approval the
  host reads them again and refuses when the branch moved, the text was changed meanwhile (edit)
  or the request is no longer open. Approving and merging also pass the commit to the forge.
- A request is taken before it is sent, so two clicks send once; one that was being sent when
  the dashboard stopped is marked failed, never repeated.
- **Where**: `Repo.change_project` (UI: "Merge requests in"; a fork whose changes stay in the
  fork names itself), else `Repo.ci_project` (a fork's upstream), else the project of the URL.
  CI runs of branches keep coming from the CI project; `anet repo ci --mr` reads the change in
  the change project.
- **Who**: the login of the host's token (11.10). `Repo.forge_account` names the login to use:
  on GitHub the CLI's token of that account is taken, and any other login is refused. A token
  that may not read its own user (GitLab answers 403, as for a fine-grained token without
  User: Read) acts as `forge_account`, else as the owner of the repo's own project; the forge
  still refuses what the token may not write.
- **Tokens** (`repos/forges/tokens.py`): named, any number per forge host, entered in the
  project's Repos view → Forge tokens (its repos' hosts only) or in Dashboard settings (every
  host). One token per host may be its default; a repo may be given its own
  (`Repo.forge_token`, a token of its host). What a repo uses, for CI, pull and merge requests
  and forge repo requests: its own token, else the host's default, else the dashboard's
  environment (`AGENT_DASHBOARD_GITLAB_TOKEN`, `GITLAB_TOKEN`, `GITLAB_PRIVATE_TOKEN`; GitHub:
  the account's CLI token, `GH_TOKEN`..., the CLI). A repo's own token also serves git over
  https (fetch and push): a credential helper reads it from the git command's environment, the
  user's helpers are left out for that command; without one git uses the machine's credentials.
  Tokens are kept in `<state>/forge-tokens.json` (600; an older `{host: token}` file reads as
  host defaults), never in the database, a backup or an agent's folder, and never sent back.
  `GET /api/forges?project=` lists per host the tokens with their logins, what each repo uses
  and as whom, and what is used without a dashboard token; `POST /api/forges/{host}/tokens`
  (`label`, `token`, `default`, `repos`), `PATCH|DELETE /api/forge-tokens/{id}` (a removed
  token's repos take the default again), `PATCH /api/repos/{id}` `forge_token`;
  `PUT /api/forges/{host}/token` still sets the host default. Agents cannot choose a token.
- Tokens need write access to pull requests (GitHub) or `api` (GitLab; fine-grained: Merge
  request write on the project changes are opened in). Agents hold none.
- API: `GET /api/repos/changes?project=`, `POST /api/repos/changes/{id}/approve|reject`.

### 11.19 A node's setup: personal environments in nodes and presets (2026-12-17)

An environment configured once on a node goes into a preset by dragging the node onto the
presets, and every task dropped in from that preset has the same environment. A
node is a template plus its running state; only the template travels.

- **Setup files** are embeds of the Copied in tab (7.1) with more options (`files/models.py`):
  `destination` (`~/...` or `/workspace/...`, `files/destination.py`; a folder is merged into
  the folder there, a file replaces the file; null: `/workspace/embedded/<name>` as before),
  `run` (a shell command run where it landed, as the agent's user), `fresh` (the host path is
  copied or cloned anew for each agent it is placed into, so a clone the user updates with
  `git pull` reaches the agents created afterwards) and `setup` (part of the node's template,
  on by default). `PATCH /api/embeds/{id}` changes them for later placements.
- **Refused destinations:** anything outside `~` and `/workspace`, `..`, the dashboard's
  `~/.terok`, and what a runtime shares between agents (`Runtime.shared_paths`; terok: its CLI
  config mounts from the roster, `~/.claude`, `~/.codex`, `~/.config/gh`, ...), also when a
  folder merged into `~` would reach one of them. Removing a setup file with a destination
  deletes nothing in the agent (what was there before cannot be told apart).
- **terok:** `put-at` and `run` in the container script (`runtime/terok/container.py`), as the
  agent's user through `podman exec`; the tar holds only directories and regular files.
- **Copies** (11.12) take the original's setup files (not those its preset gives it again,
  `from_preset`) and its task and group shares (mounts as mirrors; not the bundles its preset
  gives again); uploads are copied from their stage.
- **Presets** have `files` (`PresetFileEntry`: `path`, `mode` copy or clone, `destination`,
  `fresh` (default on), `run`), placed into each new agent of the preset as setup embeds
  (`EmbedService.apply_preset_files`, on `node.created` with a preset); a path the policy
  refuses is reported (`embed.errors`) and the others placed. The preset dialog lists them
  (`PresetFiles.tsx`, with the same options as the Copied in tab, `SetupOptions.tsx`).
- **Node to preset:** dragging an agent from the canvas onto the preset palette (it lights up)
  or "Save as preset…" in the node's actions opens the preset dialog filled from the node
  (`presets/fromNode.ts`): its model and thinking level or that they inherit, role,
  capabilities, own skills, options, setup files with host paths, and the bundles of its task
  shares. The dialog names what stays behind: files not marked as setup, uploads, links and
  shares made for this node alone.
- Not part of the template, ever: the workspace, session, transcript and messages.

### 11.17 Tasks: the automatic mode (2026-12-11)

The canvas is the manual mode: the user places agents, draws channels and prompts them. The
Tasks view (`board/`, `features/board/`) puts an automatic mode on top: the user writes a
to-do, assigns it to a project and drops presets on it, and the work starts by itself.

- **A task item** (`TaskItem`, table `board_tasks`, backed up per project, To do items with the
  dashboard) has title, description, difficulty 1-5, an agent limit, autostart, a lead, a pinned
  lead, progress, milestones and timestamps. `origin` is `user` or `observed` (raised by an agent).
  Every item past To do lives in a group, whoever raised it (`board.raise`, `board.group`).
  Difficulty (1 small – 5 very large) and priority (1 low – 5 urgent) are rated by the user or
  an agent with `tasks.observe` (`board.raise`, `board.rate`); the user's rating stays. Both
  show on every card and to-do and change there with a click; a dashed outline marks an
  agent's rating. Cards and to-dos are reordered by dragging (`order`, halfway between the new
  neighbours).
- **The log book** (table `board_log`, backed up with its project): closing an item (by hand or
  with the team's removal) writes a snapshot: title, goal, team with lead, group, ratings and
  who set them, milestones, metrics and times. It outlives the item, its team and its project
  (whose entries then become dashboard-wide); closing a reopened item again rewrites the entry
  and counts the closing. The Tasks view's "Log book" page lists entries by completion date,
  newest first, grouped by day, with a regular-expression search (case ignored) over title, goal,
  milestones, team and group, a project filter, and removal of single entries. Agents read it
  with `board.history`.
  States: `todo` (no group) → `staffing` (group, nobody started) → `running` → `review` (the lead
  said done) → `done`. Reopen goes back to `running`. Continue (the card's menu) reopens if
  needed and starts every member that does not run; each resumes its own session unprompted,
  and a lead that is gone is replaced with a handover.
- **Assign** to a project creates a group named after the title (40 characters, cut at a word)
  to the right of the canvas's top-level nodes; assign to a free top-level group adopts it.
  Back to To do (from `staffing`) removes a group the board created while it is empty.
- **The team** is every agent inside the group plus agents that joined from elsewhere in the
  project (`agents`). Adding one from the board opens the create dialog with the group as parent;
  the new agent is reported with `/joined`.
- **Start** starts every member and gives the brief to the lead only, once. The lead is the
  pinned agent while it is a member, else the highest rank (`domain/ranks`), then role, then name
  and id. The brief names the item, the team with tiers, the agent limit and the three
  `board.progress` commands. A joining agent that strictly outranks the lead takes over (no pin):
  the old lead gets a handover note, the new one the brief. Autostart starts an item as soon as it
  has a member; without it the user presses Start.
- **The agent limit** (`max_agents`) is checked in `tasks.spawn`: a spawn into the item's group
  past the limit is refused with a reason that tells the lead to reuse a member or raise a blocker.
- **Close** moves to `done`; optionally stops members that are in no other open item, or removes
  the team (below). Delete asks first (409 `needs_confirm`) and may take the group and everything
  inside with it.
- **Removing a finished team** (2026-12-11). When the lead (or an observer, for an observed item)
  reports `state: done`, the item goes to `review` and the host raises an attention item of kind
  `cleanup` in that agent's name: remove everything that belongs to the task? Its summary names the
  group with its number of agents and nested groups, the members outside the group, that their
  channels go with them, and the members kept because they are in another open item (a group holding
  a kept member stays; its other agents go one by one). The `board.progress` reply tells the agent
  that the user was asked and that it must not delete agents itself for that. The question
  (`TaskItem.cleanup`: the attention id, the agent, the plan) shows in the Attention view with
  **Remove team** and **Keep**, on the card ("Remove team?", counted in its attention number even
  when an observer outside the team asked) and in the sheet. `POST /api/board/tasks/{id}/cleanup
  {confirm}` closes the item (`done` first, so the deleted group leaves a done item) and deletes the
  group with everything inside and the other members through the path of `DELETE /api/nodes/{id}`; a
  group left empty by it goes too, upwards. The plan is computed again then: when it differs from
  the one asked about, or nobody asked (the sheet's "Close task" with "Remove its team"), the answer
  is 409 `needs_confirm` naming what goes. Keep answers the question and changes nothing (it takes
  the place of Resolve). The question resolves itself when the item is reopened, closed by hand,
  deleted, its group is deleted, or nothing is left to remove.
- **Group or project deleted**: an open item goes back to To do (the project is kept as "was in";
  when the project is gone, it is cleared); a done item keeps its history without a group.
- **Warnings**: `no_agents`, `no_lead` (nobody started can lead), `over_limit`,
  `lead_stopped` (user items only).
- **Metrics** per item: agents, messages sent by members (the `messages` table) and estimates
  from the members' context readings (`board/tokens.py`), counting a reading only when it differs
  from the agent's previous one: `tokens`, tokens read (the sum of those readings: each model call
  reads the whole context again, so one turn with 19 calls growing from 39k to 86k reads about
  1.2M); `calls`, the number of those readings (about the model calls); `tokens_new`, what entered
  a context for the first time (the first reading of each session plus every growth between
  consecutive readings; the drop of a compaction adds nothing). The card shows "~1.2M read" (its
  size uses that number) with the three in its tooltip, the sheet as a line: "19 model calls ·
  ~86k new · ~1.2M read (each call reads the whole context again; an estimate, not a bill)". They
  count what agents read, not what they were billed; agents in several items count in each.
- **Agents' side**: `tasks.observe` needs `transcripts.read` (`REQUIRES` in the registry; without
  it the capability does nothing). The reporter holds both.

| Operation | Needs | Does |
|---|---|---|
| `board.list` | `tasks.observe` | the open items of the caller's project in its scope |
| `board.raise` | `tasks.observe` | adds an observed, running item for work started without the board, always in a group: the one named (`group`), else the group holding exactly the team, else a new one named after the item (beside the caller or in `parent`) into which the listed agents beside it move when the caller holds `tasks.spawn` and may manage them; the reply names agents still called after their preset. At most 6 per caller per hour, 20 open observed items per project, no duplicate title or team |
| `board.rate` | `tasks.observe` | sets an open item's difficulty and priority; what the user rated stays |
| `board.history` | `tasks.observe` | the log book of the caller's project, newest first; `search` is a regular expression |
| `board.group` | `tasks.observe` | gives an open item without a group one, as `board.raise` does (items raised before every item needed a group) |
| `board.describe` | `tasks.observe` | fills a missing description or difficulty; never overwrites what the user wrote |
| `board.progress` | the item's lead, or `tasks.observe` | milestone (280 characters, one per item per caller per 10 minutes, the last 20 kept), percent, difficulty unless the user set it, `state: done` (the lead; an observer only on observed items; asks the user whether to remove the team) |

- **Views**: lanes per project in tab order, cards in a dense grid sized by `size.ts`
  (difficulty, agents, messages, tokens: s, m, l, xl), a side sheet per item, a Done row per lane.
  Every drag has a menu or button alternative. The canvas shows a "Task" fold-out on a group
  that carries an open item and node actions "Track as task" / "Open task".
- **API**: `GET /api/board`; `POST|PATCH|DELETE /api/board/tasks[/{id}]`; `POST
  /api/board/tasks/{id}/assign|unassign|start|joined|tell|close|cleanup|reopen|resume`; `POST /api/board/track`;
  `GET /api/board/log?project&q&limit&offset` (`q` a regular expression), `DELETE /api/board/log/{id}`.
  Events `board.updated` (the item's view) and `board.deleted`, debounced; `board.logged` (the
  entry) and `board.unlogged` for the log book.

### 11.18 Areas and tools in the header (2026-12-11)

Tasks and Compute are other parts of the dashboard, like the canvas itself; Attention, Messages,
Skills, Files, Repos and Roles are tools that show aspects of one and the same dashboard. The
header shows the difference:

- **Area switch** after the title: a segmented control `Canvas | Tasks | Compute`, one frame with
  the active segment filled (`aria-current="page"`). Canvas is active when no area is open. Tasks
  keeps its badge.
- **Tools** after a divider, as quiet buttons (Attention with its badge); an open tool is marked
  in the soft accent colour.
- **Dashboard settings** at the right end, as a gear beside the vault indicator, the "live"
  badge and the theme switch: it is about the whole dashboard, not about what is shown.
- **Two slots** in the store: `area` (null: the canvas) and `view` (the open tool). Opening a tool
  keeps the area, closing it returns to the area (Escape closes the tool first); switching the
  area closes an open tool. `openView(id, params)` routes by the view's registration, so links
  such as `openView('tasks', { task })` or `openView('bridges')` switch the area; `closeView()`
  closes the tool, else the area. A project tab, or the name of an agent in an attention item,
  shows the canvas.
- **Registration** (`ViewDef.zone`): `area`, `tools` (default) or `end`; `icon` puts an icon on the
  button instead of the title (the title stays its name and tooltip). The board and Compute
  register `area`, Dashboard settings `end`. The shell keys nothing on view ids.
- Areas are still drawn by the full-screen drawer over the canvas; its close button is "Back to
  canvas". Canvas keys are off while an area is open.
