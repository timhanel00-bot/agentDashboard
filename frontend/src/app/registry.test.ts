import { describe, expect, it } from 'vitest';
import type { GraphNode } from '../api/types';
import { actionsFor, Registry, type NodeAction } from './registry';

describe('Registry', () => {
  it('sorts by order then id and replaces by id', () => {
    const r = new Registry<{ id: string; order?: number; v: number }>();
    r.register({ id: 'b', v: 1 });
    r.register({ id: 'a', v: 1 });
    r.register({ id: 'z', order: 0, v: 1 });
    r.register({ id: 'b', v: 2 });
    expect(r.list().map((i) => `${i.id}${i.v}`)).toEqual(['z1', 'a1', 'b2']);
  });

  it('unregisters and notifies subscribers', () => {
    const r = new Registry<{ id: string }>();
    let calls = 0;
    r.subscribe(() => (calls += 1));
    const off = r.register({ id: 'x' });
    off();
    expect(r.list()).toEqual([]);
    expect(calls).toBe(2);
  });
});

describe('actionsFor', () => {
  const agent = { id: 'a', kind: 'agent', state: 'idle' } as GraphNode;
  const group = { id: 'g', kind: 'group' } as GraphNode;
  const actions: NodeAction[] = [
    { id: 'chat', label: 'Chat', kinds: ['agent'], run: () => {} },
    { id: 'del', label: 'Delete', kinds: ['agent', 'group'], run: () => {} },
    { id: 'stopped-only', label: 'X', kinds: ['agent'], when: (n) => n.kind === 'agent' && n.state === 'stopped', run: () => {} },
  ];

  it('filters by kind and predicate', () => {
    expect(actionsFor(agent, actions).map((a) => a.id)).toEqual(['chat', 'del']);
    expect(actionsFor(group, actions).map((a) => a.id)).toEqual(['del']);
  });
});
