import { describe, expect, it } from 'vitest';
import type { TranscriptEntry } from '../../api/types';
import { buildTranscript, mergeEntries, type ToolItem } from './transcript';

let seq = 0;
const e = (kind: TranscriptEntry['kind'], data: Record<string, unknown>, at?: number): TranscriptEntry => ({
  seq: at ?? ++seq,
  agent: 'a',
  session_id: 's',
  ts: '2026-01-01T00:00:00Z',
  kind,
  data,
});

describe('buildTranscript', () => {
  it('joins interleaved text and thought chunks into separate blocks in order', () => {
    const { items } = buildTranscript([
      e('user_message', { text: 'hi', source: 'user' }),
      e('agent_thought', { text: 'let me ' }),
      e('agent_thought', { text: 'think' }),
      e('agent_text', { text: 'Hello' }),
      e('agent_text', { text: ' there' }),
      e('tool_call', { id: 't1', title: 'ls', status: 'pending' }),
      e('agent_text', { text: 'done' }),
      e('turn_end', { stop_reason: 'end_turn' }),
    ]);
    expect(items.map((i) => [i.type, 'text' in i ? i.text : ''])).toEqual([
      ['prompt', 'hi'],
      ['thought', 'let me think'],
      ['text', 'Hello there'],
      ['tool', ''],
      ['text', 'done'],
      ['turn_end', ''],
    ]);
  });

  it('updates tool rows in place, also when the update arrives before the call', () => {
    const { items } = buildTranscript([
      e('tool_update', { id: 'x', status: 'completed', output: 'ok' }),
      e('tool_call', { id: 'x', title: 'grep foo', kind: 'search', status: 'pending', input: { q: 'foo' } }),
      e('tool_call', { id: 'y', title: 'build', status: 'pending' }),
      e('tool_update', { id: 'y', status: 'in_progress' }),
      e('tool_update', { id: 'y', status: 'failed', output: 'exit 1' }),
    ]);
    const tools = items as ToolItem[];
    expect(tools).toHaveLength(2);
    expect(tools[0]).toMatchObject({ title: 'grep foo', status: 'completed', output: 'ok', input: { q: 'foo' }, orphan: false });
    expect(tools[1]).toMatchObject({ title: 'build', status: 'failed', output: 'exit 1' });
  });

  it('shows the input a later update brings for a call announced with {}', () => {
    const { items } = buildTranscript([
      e('tool_call', { id: 'x', title: 'exec', status: 'pending', input: {} }),
      e('tool_update', { id: 'x', status: 'in_progress', input: { command: 'nvidia-smi' } }),
      e('tool_update', { id: 'x', status: 'completed', output: 'ok' }),
      e('tool_update', { id: 'y', status: 'in_progress', input: { q: 'early' } }),
      e('tool_call', { id: 'y', title: 'grep', status: 'pending', input: {} }),
    ]);
    const [x, y] = items as ToolItem[];
    expect(x).toMatchObject({ status: 'completed', input: { command: 'nvidia-smi' } });
    expect(y.input).toEqual({ q: 'early' });
  });

  it('ignores replayed entries and sorts by seq', () => {
    const a = e('user_message', { text: 'q', source: 'user' }, 100);
    const b = e('agent_text', { text: 'one' }, 101);
    const c = e('agent_text', { text: ' two' }, 102);
    const d = e('turn_end', { stop_reason: 'end_turn' }, 103);
    const live = buildTranscript([a, b, c]);
    // Reconnect: the reloaded page overlaps what arrived live, and arrives out of order.
    const replay = buildTranscript(mergeEntries([a, b, c], [d, c, b, a]));
    expect(live.inTurn).toBe(true);
    expect(replay.inTurn).toBe(false);
    expect(replay.items.map((i) => i.type)).toEqual(['prompt', 'text', 'turn_end']);
    expect(replay.items[1]).toMatchObject({ text: 'one two' });
  });

  it('marks prompt sources, permissions, compaction and usage', () => {
    const t = buildTranscript([
      e('user_message', { text: '[network] 1 new message', source: 'message' }),
      e('permission_request', { id: 'p1', title: 'rm', options: [{ id: 'allow', label: 'Allow' }] }),
      e('usage', { used: 150000, size: 200000 }),
      e('permission_request', { id: 'p2', title: 'edit', options: [] }),
      e('permission_response', { id: 'p1', choice: 'allow' }),
      e('compaction', { id: 'c', trigger: 'auto', status: 'started', before: { used: 150000, size: 200000 } }),
      e('compaction', { id: 'c', trigger: 'auto', status: 'done', after: { used: 15000, size: 200000 } }),
      e('error', { message: 'boom' }),
    ]);
    expect(t.items[0]).toMatchObject({ type: 'prompt', source: 'message' });
    expect(t.items[1]).toMatchObject({ type: 'permission', choice: 'allow' });
    expect(t.pending).toEqual(['p2']);
    expect(t.usage).toEqual({ used: 150000, size: 200000 });
    const compactions = t.items.filter((i) => i.type === 'compaction');
    expect(compactions).toHaveLength(1);
    expect(compactions[0]).toMatchObject({ status: 'done', before: { used: 150000 }, after: { used: 15000 } });
    expect(t.items.at(-1)).toMatchObject({ type: 'error', message: 'boom' });
  });

  it('treats a null permission response as void', () => {
    const t = buildTranscript([
      e('permission_request', { id: 'p', title: 'x', options: [] }),
      e('permission_response', { id: 'p', choice: null }),
    ]);
    expect(t.pending).toEqual([]);
    expect(t.items[0]).toMatchObject({ choice: null });
  });
});
