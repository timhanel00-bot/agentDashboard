# Vendor recordings

What the real vendor adapters and CLIs sent, replayed by the vendor tests. Re-record after
upgrading an adapter or Claude Code, then run `pytest tests/vendors`. No recording spends tokens:
none of them sends a prompt to a model.

| File | What | Recorded with |
| --- | --- | --- |
| `claude.jsonl` | claude-agent-acp 0.110.0: `initialize`, `session/new` | `tools/probe_vendors.py IMAGE --vendor claude` |
| `codex.jsonl` | codex-acp 0.16.0: `initialize`; `session/new` without a login | `tools/probe_vendors.py IMAGE --vendor codex --network` (npx fetches the adapter) |
| `opencode.jsonl` | OpenCode 1.19.6: `initialize`, `session/new` | `tools/probe_vendors.py IMAGE --vendor opencode` |
| `claude-api-badkey.jsonl` | Claude Code 2.1.330 `--print` stream-json with an invalid key | below, `--network slirp4netns` |
| `claude-api-offline.jsonl` | the same without a network (the "can't reach the API" case), cut after 9 retries | below, `--network none` |

`IMAGE` is a terok task image of the dashboard (`podman images 'agentdash-*'`). Logged-in
codex answers are not recorded (that needs a login); `replay_agent.py --codex-authed` plays
them as codex-acp's source describes them.

Claude API recordings (no credentials in the container, `HOME` is empty):

```sh
printf '%s\n' '{"type":"user","message":{"role":"user","content":[{"type":"text","text":"hi"}]}}' |
timeout 150 podman run --rm -i --network none -e HOME=/tmp/h \
  -e ANTHROPIC_API_KEY=sk-ant-api03-invalid-key-for-a-recorded-test-0000 \
  --entrypoint sh IMAGE -c 'mkdir -p /tmp/h; cd /tmp/h; exec claude --print \
  --output-format stream-json --verbose --input-format stream-json --permission-prompts host \
  --permission-prompt-tool stdio --permission-mode acceptEdits \
  --session-id 8f1d2c3b-0000-4000-8000-000000000001' > claude-api-offline.jsonl
```

The live check `AGENT_DASHBOARD_VENDOR_IMAGE=IMAGE pytest tests/vendors/test_live_vendors.py`
runs the real adapters of an image through the dashboard's ACP client.
