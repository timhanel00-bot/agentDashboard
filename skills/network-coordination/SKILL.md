---
name: network-coordination
description: Message every agent in your scope with or without a channel, and how far that reaches. Comes with the coordinator role and the capability messages.scope. Read it before messaging agents you have no channel to.
---

# Reaching your whole scope

You hold `messages.scope`, by the coordinator role or on its own: you may message every node in your **scope** (your siblings and everything inside sibling
groups), with or without a drawn channel. It lets you talk, not change anything. A
coordinator cannot create, edit, delete, start or stop anything or change channels, but may
restart an agent in its scope (`anet ctl tasks.restart {"agent", "reason"}`).

## Commands

- `anet peers`: your scope, and who runs. Only running agents receive.
- `anet send <agent> <text>`: one agent, directly. Without a shared channel the host opens a
  dashed one (30 minutes at most).
- `anet send --all <group|channel> <text>`: every running agent in it; answers come to you only.
- `anet open <node> [--minutes N]` opens or reopens a channel; `anet close <channel>` closes it.
- `anet broadcast <text>`: everyone in your scope (`network-broadcast`).

## Channels you open are temporary

They close after the minutes you chose (30 at most) with a `[network]` note; answers reach you
only while open. Open for as long as the exchange needs; when waiting longer, `anet open`
again (it restarts the time). Never keep one open "just in case".

## Doing it well

- Message the agent that owns the work; use `--all` only when every member needs it.
- Each message stands alone: goal, context, what you need back. Do not repeat instructions.
- Stopped agents, new agents, settings, channels: ask a manager in your scope, or the user
  (`anet blocker <what and why>`).
- A refused request names the reason: do not retry it another way.
