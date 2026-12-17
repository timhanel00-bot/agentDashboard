# Presets

Skills on a preset reach every agent made from it later; agents that exist keep theirs (give
them skills with `agents.configure`, if you hold it). `anet ctl presets.list` and
`presets.read '{"preset": "worker"}'` show presets to everyone. With `presets.configure`, which
only the user grants:

- `presets.configure '{"preset": "worker", "add_skills": ["..."]}'` also takes
  `remove_skills`, `skills`, `instructions`, `description`, `capabilities`, `options`. A
  built-in preset is saved as the user's own version.
- `presets.create '{"name": "...", "copy_of": "worker", ...}'` and `presets.delete` (a user's
  version of a built-in one: the built-in one comes back).
- Refused: manager presets, presets carrying a capability or role you could not hand out,
  and host files, runtime, CLI and model, which stay the user's.
