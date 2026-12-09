import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { countsByAgent, openItems, useAttention, type AttentionItem } from './store';

const item = (id: string, agent: string, extra: Partial<AttentionItem> = {}): AttentionItem => ({
  id,
  agent,
  kind: 'blocker',
  summary: `needs ${id}`,
  created_at: `2026-01-0${id.length}T00:00:00Z`,
  resolved_at: null,
  project: 'p1',
  ...extra,
});

function respond(status: number, body: unknown) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }));
}

describe('attention store', () => {
  beforeEach(() => useAttention.setState({ items: {}, available: false, loaded: false }));
  afterEach(() => vi.unstubAllGlobals());

  it('is empty and marked unavailable when the endpoint is missing', async () => {
    vi.stubGlobal('fetch', respond(404, { detail: 'Not Found' }));
    await useAttention.getState().load();
    expect(useAttention.getState()).toMatchObject({ items: {}, available: false, loaded: true });
  });

  it('loads open items and follows events', async () => {
    vi.stubGlobal('fetch', respond(200, [item('i1', 'a1')]));
    await useAttention.getState().load();
    expect(Object.keys(useAttention.getState().items)).toEqual(['i1']);

    useAttention.getState().apply({ type: 'attention.created', ts: 't', data: item('i22', 'a1') });
    useAttention.getState().apply({ type: 'attention.created', ts: 't', data: { item: item('i333', 'a2') } });
    expect(countsByAgent(useAttention.getState().items)).toEqual({ a1: 2, a2: 1 });

    useAttention.getState().apply({ type: 'attention.resolved', ts: '2026-02-01T00:00:00Z', data: item('i1', 'a1') });
    expect(openItems(useAttention.getState().items).map((i) => i.id)).toEqual(['i333', 'i22']);
  });

  it('resolves through the API', async () => {
    const fetch = respond(200, item('i1', 'a1', { resolved_at: '2026-02-01T00:00:00Z' }));
    vi.stubGlobal('fetch', fetch);
    useAttention.setState({ items: { i1: item('i1', 'a1') } });
    await useAttention.getState().resolve('i1');
    const request = (fetch.mock.calls[0] as unknown as [Request])[0];
    expect(request.method).toBe('POST');
    expect(new URL(request.url).pathname).toBe('/api/attention/i1/resolve');
    expect(openItems(useAttention.getState().items)).toEqual([]);
  });
});
