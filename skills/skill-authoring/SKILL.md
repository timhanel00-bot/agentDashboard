---
name: skill-authoring
description: Write, improve or trim a skill in the shared skill repository through anet ctl skills.write, with the right layout, a description that gets the skill picked at the right time, small evidence-backed edits, and trimming that keeps skills short. Use before creating, editing, shortening or reverting any skill.
---

# Writing skills

A skill is a directory in the shared repository that agents read before a task it describes.
Every agent that has it sees your change: write for a capable reader who has not seen your
problem.

## Layout

`<name>/SKILL.md` is required (frontmatter, then the instructions). Optional: `references/`
(longer material the SKILL.md points to), `scripts/` (helper scripts), `agents/` (per-CLI
metadata).

- `<name>`: lowercase letters, digits and `-`, at most 64 characters.
- `SKILL.md` starts with YAML frontmatter (between `---` lines) holding exactly the skill's
  `name` and a `description` (at most 1024 characters).

- No other top-level files, no hidden files, no `..` in paths, no symlinks. The host refuses
  anything else with a message that says what is wrong.

## The description decides when the skill is used

Agents see only name and description until they open the skill. Say what it does and when to
use it, in the words a task would contain ("CI failure", "merge request"). A vague description
means the skill is never read.

## The body

- Lead with the procedure: numbered steps for workflows, short rules for conventions.
- Be concrete: exact commands, paths, flags, and what output to expect. Show the correct way,
  not only what to avoid.
- Keep it under 600 words (see Trimming); long references go into `references/`.
- State the hard limits that apply (no merging, pushing and publishing need the user, never
  print secrets) where the workflow touches them. Never weaken them.
- No incident logs, agent names, dates, secrets or internal host details.

## Making a change

1. Read the current text and history first: `anet ctl skills.read '{"name": "..."}'`,
   `anet ctl skills.history '{"name": "..."}'`. Do not undo the user's edits.
2. Make one focused change. Send the complete new content of each file you change:

   ```sh
   python3 - <<'EOF' > /tmp/req.json
   import json, pathlib
   print(json.dumps({
       "name": "release-notes",
       "files": {"SKILL.md": pathlib.Path("SKILL.md").read_text()},
       "why": "Agents listed reverted commits twice (worker-2, seq 410-460); add a dedup step.",
   }))
   EOF
   anet ctl skills.write "$(cat /tmp/req.json)"
   ```

   `delete: ["references/old.md"]` removes files. `why` (required, stored with the revision)
   is the evidence and the intent in one or two sentences.
3. Read the skill back. If the change was wrong, restore the previous version with
   `anet ctl skills.revert '{"name": "...", "revision": "<id from skills.history>", "why": "..."}'`.
   Agents get the new version automatically.

## Trimming

Skills grow by small additions; trimming takes them back down. `anet ctl skills.list` shows
each skill's `words` and `over_limit` (above the soft limit, 600 words of `SKILL.md`), and
`skills.history` shows the size of earlier versions.

1. One skill per change; note its word count.
2. Cut, in this order: text repeated inside the skill or in another skill the same agents
   have; steps for tools, paths or workflows that no longer exist; generic advice; material
   only some tasks need (move it to `references/` and say when to read it).
3. Keep every hard rule word for word in meaning (no merging, no pushing to protected
   branches, pushing and publishing need the user, never print secrets), and every rule the
   transcripts show agents still rely on. When unsure, keep it.
4. Add nothing new in a trim.
5. Write `why` as `trim: <before> -> <after> words; dropped <what>; kept <notable rules>`.
6. Read it back. A trim that lost a rule in use is reverted, not patched.

## Presets

To give presets skills (new agents start with them), read `references/presets.md`.
