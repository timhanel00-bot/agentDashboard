---
name: network-broadcast
description: Send one message to every agent in your scope with anet broadcast, and know when not to. Comes with the capability messages.scope, which coordinators and managers hold. Read it before telling many agents the same thing.
---

# Broadcast

`anet broadcast <text>` sends one message to every agent in your scope (your siblings and
everything inside sibling groups), with no channel needed. `--group <name>` narrows it to the
agents inside one group in your scope; `--text-file F` takes long text from a file. It is stored
once and shown once, as "broadcast to N agents".

## When it is the right tool

- A convention changed that everyone must follow from now on (a branch, a path, a rule).
- Stop or pause: "stop pushing to X", "hold all runs until the cluster is back".
- A shared resource is down or back up.
- A result everyone needs (a decision, a release, a fixed root cause).

## When it is not

- Handing out work: give each agent its own task with `anet send <agent>`.
- Anything meant for one or two agents, questions to a specific agent, and status chatter.
- Repeating a broadcast: say it once, clearly. You have a small budget (a few per minute).

## Writing one

Lead with what changes for the reader and what they should do, in one or two sentences, then
the reason and any detail. Say whether you need answers; most broadcasts need none.

## Answers

A recipient answers with `anet send --reply-to <broadcast id> <you> <text>`. The answer reaches
you only, never the other recipients. If you receive a broadcast, answer only when you have
something the sender needs, and never answer with a broadcast of your own.
