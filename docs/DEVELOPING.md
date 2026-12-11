# Developing agentDashboard

Read `docs/PLAN.md` first; this file is how to plug into the WP-0 skeleton. Edit only the
paths your package owns (PLAN.md section 10). Nobody edits `app.py`, `features.ts`, the shell
or the registries to add a feature: you add files in your own folders.

## Run and test

```
make setup     # venv in ~/.local/share/agentDashboard/venv (never in the project) + npm install
make check     # ruff check + format check, eslint, tsc, pytest, vitest
make build     # frontend/dist (served by the backend)
make types     # regenerate frontend/src/api/schema.d.ts from the backend's OpenAPI
bin/agentDashboard            # http://127.0.0.1:8737, API + built frontend
bin/agentDashboard --dev      # backend with reload; beside it: npm --prefix frontend run dev
                              # (Vite on http://127.0.0.1:5173 proxies /api and /ws)
make format    # ruff format + autofix
make e2e       # build, then the Playwright walk-through (frontend/e2e/) in headless Chromium
```

`make e2e` is not part of `make check`. It starts its own server on the fake runtime (port
`E2E_PORT`, default 8750, fresh state in `E2E_HOME`, default a temp dir). `E2E_SHOTS=<dir>`
also saves screenshots of the main screens in both themes and at 2560x1440. First time:
`npx --prefix frontend playwright install chromium-headless-shell`.

Vendor contract tests: `tests/vendors` (one module per vendor: `test_claude.py`,
`test_claude_api.py`, `test_codex.py`, `test_opencode.py`). They run `TerokRuntime.open_session`
into replays of recordings made from the real adapters (`tools/probe_vendors.py`,
`tests/vendors/fixtures/README.md`). When a vendor upgrade breaks agents, re-record, run them,
and add a test for the new behaviour before fixing the code.

Run one backend test file: `~/.local/share/agentDashboard/venv/bin/python -m pytest tests/graph`.
`AGENT_DASHBOARD_HOME=<dir>` moves all state and config into `<dir>/state` and `<dir>/config`;
tests set it automatically. New Python dependency: add it to `pyproject.toml` (smallest edit,
name it in your hand-back) and rerun `make setup-backend`. New npm dependency: `npm --prefix
frontend install <pkg>`, also named in your hand-back.

## Backend: a feature package

Create `src/agent_dashboard/<pkg>/` with `__init__.py` and a `feature.py`. Every module named
`feature` anywhere under `agent_dashboard` is discovered (`features.py`); a nested package such
as `runtime/terok/feature.py` works the same. All names are optional:

```python
# src/agent_dashboard/messaging/feature.py
from fastapi import APIRouter
from agent_dashboard.services import Services, ServicesDep

router = APIRouter(tags=["messaging"])          # use full paths, /api/...

def register(services: Services) -> None:       # sync, at app build, before startup
    services.provide("messaging", MessageRouter(services))
    services.bus.subscribe("node.deleted", on_node_deleted)
    services.sessions.instruction_providers.append(network_instructions)

async def startup(services: Services) -> None: ...
async def shutdown(services: Services) -> None: ...

async def poll_outboxes(services: Services) -> None:   # started after startup, cancelled at
    while True:                                        # shutdown; loop with your own sleep
        ...
        await asyncio.sleep(1)

background_tasks = [poll_outboxes]

@router.get("/api/messages")
async def list_messages(services: ServicesDep, agent: str | None = None): ...
```

A feature that fails to import is skipped and listed under `failed` in `GET /api/health`, so
your work in progress does not break the others; your own tests will fail, which is the point.

`Services` (`services.py`): `config`, `store`, `bus`, `graph`, `runtimes`, `sessions`, plus
`provide(name, obj)` / `get(name)` for services between packages. Call `services.get(...)` at
request or hook time, never at import time.

Exceptions mapped to HTTP: `graph.core.NotFound` 404, `graph.core.GraphError` 400,
`sessions.service.SessionError` 409, `runtime.RuntimeFailure` 409. Raise them (or
`HTTPException`) from your code.

## Tables

Put `MIGRATIONS` in `src/agent_dashboard/<pkg>/tables.py`. Each entry is applied once, in order,
tracked per module; append new entries, never edit applied ones. An entry may hold several
statements.

```python
MIGRATIONS = [
    """
    CREATE TABLE messages (id TEXT PRIMARY KEY, channel TEXT, data TEXT NOT NULL);
    CREATE INDEX messages_channel ON messages(channel);
    """,
]
```

Every table also says whether backups hold it, next to its migrations: `BACKUP` maps a table to
its section (`graph`, `messages`) and the condition that selects one project's rows, or to `None`
when it is left out on purpose; `BACKUP_GENERAL` selects rows that belong to no project. See
`store/backup.py`; a test fails for a table that is in neither.

Use `services.store`: `execute`, `query`, `query_one`, and `with services.store.tx():` for
several writes. Ids come from `agent_dashboard.store.new_id()`; JSON columns from
`store.dumps(...)`. Do not touch another package's tables; go through its service.

## Domain models

Shared models are in `agent_dashboard.domain` (`graph.py`, `sessions.py`, `messages.py`).
Add yours in your own module (`domain/<topic>.py` or inside your package) and import from the
module; `domain/__init__.py` re-exports nothing. Response models should subclass
`agent_dashboard.domain.base.DomainModel` so defaulted fields stay required in TypeScript.
Changing a shared model owned by WP-0 is an edit in someone else's path: keep it minimal.

## Graph

`services.graph` (`graph/service.py`) persists and publishes; the algorithms are pure functions
on `GraphState` (`graph/core.py`, tested in `tests/graph/test_core.py`):

- `services.graph.resolve_members(channel_id) -> set[agent_id]`: who receives on a channel.
- `services.graph.scope(agent_id) -> set[node_id]`: the node's scope (what a coordinator may
  message and a manager may manage, PLAN.md 11.6).
- `services.graph.load()` gives a `GraphState` snapshot: `channels_of(agent)`, `ports(group)`,
  `level(node)`, `descendants(node)`, `in_scope(a, b)`, ...
- Changes: `services.graph.mutate(lambda s: s.connect(a, b, kind="dynamic", opened_by=a))`.
  `connect` routes across groups through ports. Also `add_edge`, `remove_edge`, `move`, `stack`,
  `dissolve`, `remove_node`. `mutate` writes the diff and publishes the events.
- `services.graph.update_agent(id, **fields)` / `get_agent(id)` / `agents()`.

## Events

`services.bus.publish("message", data)` (data: a pydantic model or JSON-able dict) goes to
every subscriber and to the WebSocket `/ws` as `{type, ts, data}`. Name events
`<area>` or `<area>.<verb>` (`attention.created`, `skill.updated`). Consume in Python with
`services.bus.subscribe("attention", handler)` (prefix match; async handlers run as tasks).
Core events: `node.*`, `channel.*`, `edge.*` (`created`/`updated`/`deleted`), `agent.state`
`{agent, state}`, `session.event` (a `TranscriptEntry`), `session.queue` `{agent, queue}`.

## Sessions (`services.sessions`)

- `start_agent`, `stop_agent`, `restart_agent`, `dispose_agent` (before deleting a node).
- `enqueue(agent_id, text, source)`: `source` is `user`, `message`, `wake` or `system`; user
  entries jump ahead of queued non-user entries. `queue(id)`, `is_idle(id)`,
  `last_turn_end(id)`, `usage(id)`.
- `report_status(agent_id, status, text)` for `anet status`; `record(agent_id, session_id,
  SessionEvent(...))` to add a transcript entry yourself.
- Hooks (append in `register`): `instruction_providers` (`fn(agent) -> str`, sections after the
  role instructions on every start; `reinstall_instructions(id)` to refresh), `on_started`,
  `on_stopped`, `on_turn_end`, `on_permission_request`.
- WP-F: `maybe_autocompact(agent_id)` is the marked hook called at every turn end (returns
  False now); `compact`, `respond_permission`, `cancel` already work.

## Runtimes

Implement `agent_dashboard.runtime.AgentRuntime` and register from your own package:

```python
# src/agent_dashboard/runtime/terok/feature.py
def register(services):
    services.runtimes.register(TerokRuntime(services.config))
```

Your `AgentSession` subclass calls `super().__init__(session_id)`, emits normalized events
with `self.emit(SessionEvent(kind=..., data=...))` (shapes in `domain/sessions.py`), returns the
stop reason from `prompt`, and calls `self.end_events()` in `close`. Use
`services.config.runtime_dir("<name>")` for scratch files. `runtime/fake.py` is the reference.

## Testing against FakeRuntime

Fixtures (`tests/conftest.py`): `client` (TestClient with lifespan, base URL
`http://127.0.0.1`), `app`, `services` (async tests, no lifespan), and an automatic
`AGENT_DASHBOARD_HOME` in a temp dir. Put your own fixtures in `tests/<pkg>/conftest.py`.
WebSocket in tests: `client.websocket_connect("ws://127.0.0.1/ws")` (the full URL matters: the
host check rejects `testserver`). Helpers in `agent_dashboard.testing`: `create_agent(client)`,
`add_agent(services)`, `run_turn(client, id, text)` (returns that turn's transcript rows),
`agent_text(rows)`, `wait_until`, `await_until`.

The fake agent echoes every prompt as `echo: <text>`. Prompt lines starting with a directive
are executed instead (several per prompt, in order):

| Directive | Effect |
|---|---|
| `send <target> <text>` | outbox `message` entry, `channel` = target as written |
| `open <node>` / `close <channel>` | outbox `open` / `close` entry |
| `status <state> [text]` | outbox `status` entry, `args.status` |
| `block <text>` | outbox `blocker` entry |
| `sleep <s>` | wait, cancellable |
| `think <text>` / `tool <title>` | `agent_thought` / `tool_call` + `tool_update` |
| `permission <title>` | `permission_request`, waits for `respond_permission` (reply echoes the choice) |
| `usage <used> [size]` | `usage` event |
| `error <text>` / `fail <text>` | `error` event / turn fails with stop reason `error` |
| `die` | simulates the agent process exiting: the agent goes to `error`, its queue is kept until a restart (`FakeSession.simulate_exit()` does the same between turns) |

Outbox entries follow PLAN.md 4.1 and land in `runtime.mailbox_dir(agent)/outbox/`; to deliver
to a fake agent, write into its `inbox/` and enqueue a nudge. `services.runtimes.get("fake")`
exposes `instructions[agent_id]`, `sessions[agent_id].prompts`, `running`.

## Frontend

```
src/api/      generated schema.d.ts, client.ts (api + unwrap), types.ts (aliases), events.ts
src/ui/       tokens.css (variables, light/dark), ui.css (ad-* classes), index.tsx (primitives)
src/app/      Shell, Inspector, CreateAgentDialog, store.ts, registry.ts, core.tsx
src/features/<name>/index.ts(x)   imported automatically; registers your feature
```

Register from `src/features/<name>/index.tsx` (see `app/registry.ts` for the types):

```tsx
registerInspectorTab({ id: 'skills', title: 'Skills', kinds: ['agent', 'group'], component: SkillsTab });
registerView({ id: 'messages', title: 'Messages', placement: 'drawer', component: MessagesView });
registerView({ id: 'tasks', title: 'Tasks', placement: 'fullscreen', zone: 'area', component: BoardView });
registerCreateAgentSection({ id: 'bridge', title: 'Bridge', component: ({ draft, update }) => ..., validate });
registerNodeAction({ id: 'open-chat', label: 'Open chat', kinds: ['agent'], run: (n, ctx) => ctx.openView('chat', { agent: n.id }) });
registerPaletteSection({ id: 'presets', title: 'Presets', component: PresetList });
setCanvas(DashboardCanvas);   // WP-A
```

Same id again replaces the entry; lists sort by `order` (default 100). Views get
`{ params, close }`; open one with `useDashboard.getState().openView(id, params)`. A view's `zone`
places it in the header (PLAN.md 11.18): `area` (the area switch beside the canvas), `tools`
(default; opens over the current area) or `end` (dashboard-wide, at the right end).
WP-A and WP-F own `features/canvas`, `features/inspector` and `features/chat`: those are thin
placeholders, replace them freely (keep the `chat` view id and `open-chat` action, or register
your own).

State: `useDashboard` (zustand, `app/store.ts`) holds nodes, edges, channels, ports, levels,
runtimes, loaded transcripts, queues, selection, open area and tool view, theme. Keep your feature's state in
your own zustand store and subscribe to server events with `onEvent('message', fn)` or the
`useServerEvent('message', fn)` hook. Never open a second WebSocket.

API: `await unwrap(api.GET('/api/network'))`; paths and bodies are typed from `schema.d.ts`.
After adding or changing backend routes or models run `make types` (it imports all feature
packages, so the file covers everyone's routes; just rerun it if another package changed).
Alias new types in your own feature, not in `api/types.ts`.

UI: use the primitives from `src/ui` (`Button`, `TextInput`, `TextArea`, `Select`, `Checkbox`,
`Field`, `Section`, `Tabs`, `Badge`, `StateBadge`, `Dialog`, `Drawer`, `EmptyState`,
`ErrorText`, `Spinner`, `Row`, `Stack`) and the CSS variables in `tokens.css` (colours,
`--space-*`, `--radius-*`, `--state-<agent state>`, `--graph-*`). No hard-coded colours, so dark
mode works.

Tests: `*.test.ts(x)` next to the code, vitest + jsdom + Testing Library. Stub `fetch` with
`vi.stubGlobal('fetch', ...)` (the client resolves it late) and `WebSocket` likewise; see
`src/app/Shell.test.tsx`.
