import { beforeEach, describe, expect, it } from 'vitest';
import type { TranscriptEntry } from '../api/types';
import { dispatchEvent, onEvent, useDashboard } from './store';

const ev = (type: string, data: unknown) => ({ type, ts: '2026-01-01T00:00:00Z', data });

const entry = (seq: number, kind: TranscriptEntry['kind'] = 'agent_text'): TranscriptEntry => ({
  seq,
  agent: 'a1',
  session_id: 's',
  ts: 't',
  kind,
  data: { text: `t${seq}` },
});

describe('store events', () => {
  beforeEach(() => {
    useDashboard.setState({ nodes: {}, edges: {}, channels: {}, transcripts: {}, selectedId: null });
  });

  it('applies node events and clears a deleted selection', () => {
    dispatchEvent(ev('node.created', { id: 'n1', kind: 'group', name: 'g', parent: null }));
    useDashboard.getState().select('n1');
    expect(useDashboard.getState().nodes.n1.name).toBe('g');
    dispatchEvent(ev('node.updated', { id: 'n1', kind: 'group', name: 'h', parent: null }));
    expect(useDashboard.getState().nodes.n1.name).toBe('h');
    dispatchEvent(ev('node.deleted', { id: 'n1' }));
    expect(useDashboard.getState().nodes.n1).toBeUndefined();
    expect(useDashboard.getState().selectedId).toBeNull();
  });

  it('appends session events only to loaded transcripts, without duplicates', () => {
    dispatchEvent(ev('session.event', entry(1)));
    expect(useDashboard.getState().transcripts.a1).toBeUndefined();
    useDashboard.setState({ transcripts: { a1: [entry(1)] } });
    dispatchEvent(ev('session.event', entry(1)));
    dispatchEvent(ev('session.event', entry(2)));
    expect(useDashboard.getState().transcripts.a1.map((e) => e.seq)).toEqual([1, 2]);
  });

  it('notifies listeners by prefix', () => {
    const seen: string[] = [];
    const off = onEvent('message', (e) => seen.push(e.type));
    dispatchEvent(ev('message', {}));
    dispatchEvent(ev('message.updated', {}));
    dispatchEvent(ev('messages', {}));
    off();
    dispatchEvent(ev('message', {}));
    expect(seen).toEqual(['message', 'message.updated']);
  });
});
