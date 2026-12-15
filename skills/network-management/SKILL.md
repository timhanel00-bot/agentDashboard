---
name: network-management
description: Your role as a manager, what it lets you change and how far it reaches, with the exact anet ctl operations. Comes with the manager option. Read it before creating, changing, starting, stopping or deleting agents, groups or channels.
---

# You are a manager

Your **scope** is your siblings and everything inside sibling groups, at any depth. In it you
may message every node (as a coordinator does) and create, change, start, stop and delete
agents and groups, and add or remove channels.

## Operations (`anet ctl <op> '<json>'`)

| Goal | Operation |
|---|---|
| look | `network.read`, `network.agent {"agent"}` |
| new agent | `tasks.spawn {"preset", "name", "parent"?, "prompt"?}` |
| new group | `groups.create {"name", "parent"?, "members"?}` |
| change | `agents.configure {"node", "name"?, "role_instructions"?, "add_skills"?, "options"?, ...}` |
| run | `tasks.start`, `tasks.stop`, `tasks.restart`, `tasks.delegate`/`tasks.command {"agent", "prompt"}` |
| delete | `agents.delete {"node"}` (a group goes with everything inside) |
| channels | `channels.connect {"a", "b"}`, `channels.disconnect {"edge"\|"channel"}` |
| hand down | `anet repo share\|bundle place --at` |

Messaging works as for a coordinator (`network-coordination`): `anet send <agent>` directly,
`--all <group>` to all running in it. Stopped agents receive nothing: start them first. Channels you open close after at most 30 minutes; lasting
connections are drawn ones (`channels.connect`), only when the work needs one.

## Limits (the host enforces them)

- Never yourself, a group that contains you, or a manager at your own level.
- Never a node holding more than you (a capability you lack, `unrestricted`).
- You hand out only what you hold. You may make an agent a manager only below your level,
  inside a group in your scope (`"options": {"manager": true}`, or the `manager` preset with
  `"parent"`). Only the user makes top-level managers.

## Doing it well

- Look first, change the least that works, read it back.
- Reuse idle agents, stop finished ones, delete only what you created for a finished task.
- Ask the user before deleting what they made or anything irreversible; report changes.
