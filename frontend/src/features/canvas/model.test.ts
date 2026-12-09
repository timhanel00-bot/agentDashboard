import { describe, expect, it } from 'vitest';
import type { AgentNode, Channel, Edge, GraphNode, GroupNode } from '../../api/types';
import { layoutHierarchy } from './layout';
import {
  breadcrumbs,
  buildEdges,
  buildScene,
  channelActivity,
  DYNAMIC_VISIBLE_MS,
  nextFade,
  visibleEdges,
  contains,
  decideNodeDrop,
  decidePaletteDrop,
  derivePorts,
  dropAt,
  dropModeOf,
  focusScope,
  freeSlot,
  mergeDragging,
  planPortMerge,
  planConnection,
  portNodeId,
  withChannel,
} from './model';

function agent(id: string, extra: Partial<AgentNode> = {}): AgentNode {
  return {
    id,
    kind: 'agent',
    name: id.toUpperCase(),
    parent: null,
    position: { x: 0, y: 0 },
    preset: null,
    role_instructions: '',
    runtime: 'fake',
    runtime_options: {},
    runtime_ref: null,
    agent_cli: 'claude',
    model: null,
    unrestricted: false,
    options: {
      wake_interval_s: 0,
      wake_prompt: '',
      autocompact: { enabled: false, threshold: 0.8 },
      coordinator: false,
      manager: false,
    },
    capabilities: [],
    skills: [],
    bridge_targets: [],
    state: 'idle',
    session_id: null,
    ...extra,
  } as AgentNode;
}

function group(id: string, extra: Partial<GroupNode> = {}): GroupNode {
  return {
    id,
    kind: 'group',
    name: id.toUpperCase(),
    parent: null,
    position: { x: 0, y: 0 },
    skills: [],
    ...extra,
  } as GroupNode;
}

function channel(id: string, extra: Partial<Channel> = {}): Channel {
  return {
    id,
    name: id.toUpperCase(),
    kind: 'static',
    open: true,
    opened_by: null,
    ...extra,
  } as Channel;
}

function edge(id: string, ch: string, scope: string | null, a: Edge['a'], b: Edge['b']): Edge {
  return { id, channel: ch, scope, a, b } as Edge;
}

function byId(...nodes: GraphNode[]): Record<string, GraphNode> {
  return Object.fromEntries(nodes.map((n) => [n.id, n]));
}

/*
 * Fixture: top level has orchestrator o, agent x and group g. g holds a1, a2 and nested group h
 * (holding b1). Channel c1: x -- g at the top; inside g, port c1 -- a1. Channel c2: o -- g at the
 * top, no inner wiring (unconnected port). Channel c3: a1 -- a2 inside g.
 */
const nodes = byId(
  agent('o', { preset: 'orchestrator', position: { x: 0, y: 0 } }),
  agent('x', { position: { x: 300, y: 0 } }),
  group('g', { position: { x: 600, y: 0 } }),
  agent('a1', { parent: 'g', position: { x: 30, y: 60 } }),
  agent('a2', { parent: 'g', position: { x: 320, y: 60 } }),
  group('h', { parent: 'g', position: { x: 30, y: 230 } }),
  agent('b1', { parent: 'h', position: { x: 30, y: 60 } }),
);
const channels = { c1: channel('c1'), c2: channel('c2'), c3: channel('c3') };
const edges = [
  edge('e1', 'c1', null, { node: 'x' }, { node: 'g' }),
  edge('e2', 'c1', 'g', { port: 'c1' }, { node: 'a1' }),
  edge('e3', 'c2', null, { node: 'o' }, { node: 'g' }),
  edge('e4', 'c3', 'g', { node: 'a1' }, { node: 'a2' }),
];
const none = new Set<string>();
const scene = (expanded: string[], extra: Partial<Parameters<typeof buildScene>[0]> = {}) =>
  buildScene({
    nodes,
    edges,
    channels,
    expanded: new Set(expanded),
    selectedId: null,
    ...extra,
  });

describe('buildScene', () => {
  it('shows the top level with closed groups as cards, orchestrator first and central', () => {
    const s = scene([], { selectedId: 'x' });
    expect(s.nodes.map((n) => n.id)).toEqual(['o', 'x', 'g']);
    expect(s.nodes[0].data).toMatchObject({ central: true });
    expect(s.nodes[1].selected).toBe(true);
    const g = s.nodes.find((n) => n.id === 'g')!;
    expect(g.type).toBe('group');
    expect(g.data).toMatchObject({ childCount: 3, ports: 2 });
    expect((g.data as { members: AgentNode[] }).members.map((m) => m.id).sort()).toEqual(['a1', 'a2', 'b1']);
  });

  it('expands a group in place: frame, ports on its border and members as children', () => {
    const s = scene(['g']);
    expect(s.nodes.map((n) => n.id)).toEqual(['o', 'x', 'g', portNodeId('g', 'c1'), portNodeId('g', 'c2'), 'a1', 'a2', 'h']);
    const frame = s.nodes.find((n) => n.id === 'g')!;
    expect(frame.type).toBe('frame');
    // Members are React Flow children of the frame, inside it.
    for (const id of ['a1', 'a2', 'h']) {
      const n = s.nodes.find((x) => x.id === id)!;
      expect(n.parentId).toBe('g');
      expect(contains({ x: 0, y: 0, width: frame.width!, height: frame.height! }, n.position)).toBe(true);
    }
    const port = s.nodes.find((n) => n.id === portNodeId('g', 'c2'))!;
    expect(port.parentId).toBe('g');
    expect(port.data).toMatchObject({ port: { connected: false } });
    // The frame opens where the card stood (its members' origin is the card position).
    expect(s.layout.frames.g.anchor).toEqual({ x: 600 + 0, y: 0 });
  });

  it('expands nested groups, and hides them again with their parent', () => {
    const both = scene(['g', 'h']);
    expect(both.nodes.find((n) => n.id === 'h')!.type).toBe('frame');
    expect(both.nodes.find((n) => n.id === 'b1')!.parentId).toBe('h');
    expect(both.layout.frames.h.depth).toBe(1);
    // h stays in the expanded set, but is not drawn while g is closed.
    const closed = scene(['h']);
    expect(closed.nodes.map((n) => n.id)).toEqual(['o', 'x', 'g']);
  });

  it('marks the drop target, the frame being left, and sums attention of group members', () => {
    const s = scene(['g'], {
      attention: { b1: 2, x: 1 },
      dropTarget: { id: 'h', mode: 'into' },
      leaving: 'g',
    });
    expect(s.nodes.find((n) => n.id === 'h')!.data).toMatchObject({
      attention: 2,
      dropMode: 'into',
    });
    expect(s.nodes.find((n) => n.id === 'g')!.data).toMatchObject({
      attention: 2,
      leaving: true,
    });
    expect(s.nodes.find((n) => n.id === 'x')!.data).toMatchObject({
      attention: 1,
      dropMode: null,
    });
  });
});

describe('derivePorts', () => {
  it('derives ports from outer edges and connection from inner port edges', () => {
    expect(derivePorts(nodes.g as GroupNode, edges, channels)).toEqual([
      { group: 'g', channel: 'c1', channelName: 'C1', connected: true },
      { group: 'g', channel: 'c2', channelName: 'C2', connected: false },
    ]);
  });

  it('keeps a port connected while its inner edge is only hidden (faded dynamic channel)', () => {
    const shown = edges.filter((e) => e.id !== 'e2');
    expect(derivePorts(nodes.g as GroupNode, shown, channels)[0].connected).toBe(false);
    expect(derivePorts(nodes.g as GroupNode, shown, channels, edges)[0].connected).toBe(true);
  });

  it('shows every edge of the selected edge\'s dynamic channel', () => {
    const dyn = { ...channels, c1: { ...channels.c1, kind: 'dynamic' as const } };
    expect(visibleEdges(edges, dyn, {}, 1e12, 'e1').map((e) => e.id)).toEqual(['e1', 'e2', 'e3', 'e4']);
    expect(visibleEdges(edges, dyn, {}, 1e12).map((e) => e.id)).toEqual(['e3', 'e4']);
  });

  it('gives a nested group no ports when nothing in its parent scope reaches it', () => {
    expect(derivePorts(nodes.h as GroupNode, edges, channels)).toEqual([]);
  });

  it('lists a channel once even with several outer edges', () => {
    const more = [...edges, edge('e5', 'c1', null, { node: 'o' }, { node: 'g' })];
    expect(derivePorts(nodes.g as GroupNode, more, channels).map((p) => p.channel)).toEqual(['c1', 'c2']);
  });
});

describe('buildEdges', () => {
  const layout = (expanded: string[]) => layoutHierarchy({ nodes, edges, channels, expanded: new Set(expanded) });

  it('ends outer edges at the card of a closed group and hides edges inside it', () => {
    const flow = buildEdges(edges, channels, nodes, layout([]));
    expect(flow.map((e) => [e.id, e.source, e.target])).toEqual([
      ['e1', 'x', 'g'],
      ['e3', 'o', 'g'],
    ]);
  });

  it('runs a channel through the port of an open group to the members inside', () => {
    const dyn = {
      ...channels,
      c3: channel('c3', { kind: 'dynamic', opened_by: 'a1' }),
    };
    const flow = buildEdges(edges, dyn, nodes, layout(['g']));
    expect(flow.map((e) => [e.id, e.source, e.target])).toEqual([
      ['e1', 'x', portNodeId('g', 'c1')],
      ['e2', portNodeId('g', 'c1'), 'a1'],
      ['e3', 'o', portNodeId('g', 'c2')],
      ['e4', 'a1', 'a2'],
    ]);
    expect(flow[3].data!.openedBy).toBe('A1');
    expect(flow[1].data!.viaPort).toBe(true);
    expect(flow[3].data!.viaPort).toBe(false);
    // Edges sit above frames and below cards.
    expect(flow.every((e) => e.zIndex === 40)).toBe(true);
  });

  it('spreads parallel edges between the same pair', () => {
    const two = [edge('p', 'c1', null, { node: 'x' }, { node: 'o' }), edge('q', 'c2', null, { node: 'o' }, { node: 'x' })];
    expect(buildEdges(two, channels, nodes, layout([])).map((e) => e.data!.offset)).toEqual([-0.5, 0.5]);
  });
});

describe('breadcrumbs and focus', () => {
  it('walks from the top level to the scope', () => {
    expect(breadcrumbs(nodes, 'h').map((g) => g.id)).toEqual(['g', 'h']);
    expect(breadcrumbs(nodes, null)).toEqual([]);
  });

  it('focuses the innermost open group holding the selection', () => {
    expect(focusScope(nodes, new Set(['g', 'h']), 'b1')).toBe('h');
    expect(focusScope(nodes, new Set(['g']), 'b1')).toBe('g');
    expect(focusScope(nodes, new Set(['g']), 'g')).toBe('g');
    expect(focusScope(nodes, new Set(['h']), 'b1')).toBeNull();
    expect(focusScope(nodes, none, 'x')).toBeNull();
  });
});

describe('drops', () => {
  const layout = layoutHierarchy({
    nodes,
    edges,
    channels,
    expanded: new Set(['g', 'h']),
  });
  const mid = (id: string) => {
    const r = layout.rects[id];
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  };

  it('finds the card, else the innermost open frame, else the top level', () => {
    expect(dropAt(layout, nodes, mid('a1'))).toEqual({
      type: 'card',
      id: 'a1',
      kind: 'agent',
    });
    const inH = {
      x: layout.rects.h.x + 10,
      y: layout.rects.h.y + layout.rects.h.height - 10,
    };
    expect(dropAt(layout, nodes, inH)).toEqual({ type: 'scope', scope: 'h' });
    const inG = {
      x: layout.rects.g.x + layout.rects.g.width - 10,
      y: layout.rects.g.y + layout.rects.g.height - 10,
    };
    expect(dropAt(layout, nodes, inG)).toEqual({ type: 'scope', scope: 'g' });
    expect(dropAt(layout, nodes, { x: -5000, y: 0 })).toEqual({
      type: 'scope',
      scope: null,
    });
    // A dragged group never drops into itself.
    expect(dropAt(layout, nodes, inH, 'h')).toEqual({
      type: 'scope',
      scope: 'g',
    });
  });

  it('highlights the card, or a frame other than the one the node is in', () => {
    expect(dropModeOf({ type: 'card', id: 'x', kind: 'agent' }, null)).toEqual({
      id: 'x',
      mode: 'stack',
    });
    expect(dropModeOf({ type: 'scope', scope: 'h' }, 'g')).toEqual({
      id: 'h',
      mode: 'into',
    });
    expect(dropModeOf({ type: 'scope', scope: 'g' }, 'g')).toBeNull();
  });

  const move = (dragged: string, at: Parameters<typeof decideNodeDrop>[0]['at'], to = { x: 50, y: 70 }) =>
    decideNodeDrop({ dragged: nodes[dragged], at, to, layout });

  it('stacks onto an agent and moves into a closed group', () => {
    expect(move('x', { type: 'card', id: 'o', kind: 'agent' })).toEqual({
      type: 'stack',
      target: 'o',
    });
    expect(move('x', { type: 'card', id: 'g', kind: 'group' })).toEqual({
      type: 'move',
      parent: 'g',
    });
  });

  it('keeps a member where it is released, in its frame or across a border', () => {
    const h = layout.frames.h.anchor;
    expect(move('b1', { type: 'scope', scope: 'h' }, { x: h.x + 50, y: h.y + 70 })).toEqual({
      type: 'position',
      position: { x: 50, y: 70 },
    });
    const g = layout.frames.g.anchor;
    expect(move('b1', { type: 'scope', scope: 'g' }, { x: g.x + 1000, y: g.y + 400 })).toEqual({
      type: 'move',
      parent: 'g',
      position: { x: 1000, y: 400 },
    });
    expect(move('a1', { type: 'scope', scope: null }, { x: -900, y: 400 })).toEqual({
      type: 'move',
      parent: null,
      position: { x: -900, y: 400 },
    });
    expect(move('x', { type: 'scope', scope: 'h' }).type).toBe('move');
  });

  it('decides palette drops', () => {
    const p = {
      x: layout.frames.h.anchor.x + 5,
      y: layout.frames.h.anchor.y + 300,
    };
    expect(decidePaletteDrop({ type: 'scope', scope: 'h' }, p, layout, nodes)).toEqual({
      type: 'create',
      parent: 'h',
      position: { x: 5, y: 300 },
    });
    // A drop on top of a sibling card takes the nearest free spot instead.
    const onB1 = { x: layout.frames.h.anchor.x + 40, y: layout.frames.h.anchor.y + 70 };
    const nudged = decidePaletteDrop({ type: 'scope', scope: 'h' }, onB1, layout, nodes).position;
    const b1 = { x: 30, y: 60, width: 224, height: 92 };
    expect(nudged.x >= b1.x + b1.width || nudged.x + 224 <= b1.x || nudged.y >= b1.y + b1.height || nudged.y + 120 <= b1.y).toBe(true);
    expect(decidePaletteDrop({ type: 'card', id: 'a1', kind: 'agent' }, p, layout, nodes)).toMatchObject({
      type: 'create-stack',
      parent: 'g',
      target: 'a1',
    });
    expect(decidePaletteDrop({ type: 'card', id: 'h', kind: 'group' }, p, layout, nodes).type).toBe('create-into');
  });

  it('drops into a group on the first slot no member covers', () => {
    const members = [
      agent('m1', { parent: 'h', position: { x: 30, y: 60 } }),
      agent('m2', { parent: 'h', position: { x: 330, y: 70 } }),
    ];
    expect(freeSlot(members, 'h')).toEqual({ x: 610, y: 60 });
    expect(freeSlot([], 'h')).toEqual({ x: 30, y: 60 });
  });
});

describe('connections', () => {
  it('joins two nodes of one scope with one edge, a port first', () => {
    expect(planConnection(nodes, 'a1', 'a2')).toEqual({
      channel: null,
      steps: [{ scope: 'g', a: { node: 'a1' }, b: { node: 'a2' } }],
    });
    expect(planConnection(nodes, 'a1', portNodeId('g', 'c2'))).toEqual({
      channel: 'c2',
      steps: [{ scope: 'g', a: { port: 'c2' }, b: { node: 'a1' } }],
    });
  });

  it('connects an outside agent to a nested member in one step, through every port', () => {
    const plan = planConnection(nodes, 'x', 'b1')!;
    expect(plan).toEqual({
      channel: null,
      steps: [
        { scope: null, a: { node: 'x' }, b: { node: 'g' } },
        { scope: 'g', a: { port: '' }, b: { node: 'h' } },
        { scope: 'h', a: { port: '' }, b: { node: 'b1' } },
      ],
    });
    expect(withChannel(plan.steps[2], 'c9')).toEqual({
      scope: 'h',
      a: { port: 'c9' },
      b: { node: 'b1' },
    });
  });

  it('wires a port to a member of a nested group, and to an agent outside', () => {
    expect(planConnection(nodes, portNodeId('g', 'c2'), 'b1')).toEqual({
      channel: 'c2',
      steps: [
        { scope: 'g', a: { port: 'c2' }, b: { node: 'h' } },
        { scope: 'h', a: { port: 'c2' }, b: { node: 'b1' } },
      ],
    });
    expect(planConnection(nodes, portNodeId('g', 'c1'), 'o')).toEqual({
      channel: 'c1',
      steps: [{ scope: null, a: { node: 'g' }, b: { node: 'o' } }],
    });
  });

  it('refuses impossible connections', () => {
    expect(planConnection(nodes, 'a1', 'a1')).toBeNull();
    expect(planConnection(nodes, portNodeId('g', 'c1'), portNodeId('g', 'c2'))).toBeNull();
    expect(planConnection(nodes, 'g', 'b1')).toBeNull();
    expect(planConnection(nodes, portNodeId('g', 'c1'), 'g')).toBeNull();
    expect(planConnection(nodes, 'nope', 'x')).toBeNull();
  });
});

describe('mergeDragging', () => {
  it('keeps the live position of dragged nodes when the scene is rebuilt', () => {
    const next = scene([], { dropTarget: { id: 'g', mode: 'into' } }).nodes;
    const prev = next.map((n) => (n.id === 'x' ? { ...n, position: { x: 999, y: 9 }, dragging: true } : n));
    const merged = mergeDragging(prev, next);
    expect(merged.find((n) => n.id === 'x')!.position).toEqual({
      x: 999,
      y: 9,
    });
    expect(merged.find((n) => n.id === 'g')!.data).toMatchObject({
      dropMode: 'into',
    });
    expect(mergeDragging(next, next)).toBe(next);
  });

  it('keeps measured sizes, so edges do not unmount on every refresh', () => {
    const next = scene([]).nodes;
    const prev = next.map((n) => ({
      ...n,
      measured: { width: 224, height: 92 },
    }));
    const merged = mergeDragging(prev, next);
    expect(merged.every((n) => n.measured?.width === 224)).toBe(true);
  });
});

describe('edge label placement', () => {
  it('moves the label off a card the edge runs behind', async () => {
    const { curve } = await import('./edges');
    const card = { x: 80, y: -40, width: 60, height: 80 };
    const middle = curve({ x: 0, y: 0 }, { x: 200, y: 0 }, 0).label;
    expect(middle).toEqual({ x: 100, y: 0 });
    const moved = curve({ x: 0, y: 0 }, { x: 400, y: 0 }, 0, [card]).label;
    expect(moved.x < card.x - 30 || moved.x > card.x + card.width + 30).toBe(true);
  });
});

describe('dynamic channels fade', () => {
  const chans = {
    s: { id: 's', name: 's', kind: 'static', opened_by: null } as unknown as Channel,
    d: { id: 'd', name: 'd', kind: 'dynamic', opened_by: 'coord' } as unknown as Channel,
  };
  const es = [
    { id: 'es', channel: 's', a: { node: 'x' }, b: { node: 'y' }, scope: null },
    { id: 'ed', channel: 'd', a: { node: 'coord' }, b: { node: 'y' }, scope: null },
  ] as unknown as Edge[];
  const t0 = Date.parse('2026-12-05T17:00:00Z');
  const activity = channelActivity([{ channel: 'd', created_at: '2026-12-05T17:00:00Z' }]);

  it('shows a dynamic channel only for a while after a message', () => {
    expect(visibleEdges(es, chans, activity, t0 + 1000).map((e) => e.id)).toEqual(['es', 'ed']);
    expect(visibleEdges(es, chans, activity, t0 + DYNAMIC_VISIBLE_MS + 1).map((e) => e.id)).toEqual(['es']);
    expect(visibleEdges(es, chans, {}, t0).map((e) => e.id)).toEqual(['es']);
    expect(nextFade(es, chans, activity, t0 + 1000)).toBe(DYNAMIC_VISIBLE_MS - 1000);
    expect(nextFade(es, chans, activity, t0 + DYNAMIC_VISIBLE_MS)).toBeNull();
  });

  it('keeps it while it or one of its agents is selected', () => {
    const late = t0 + 10 * DYNAMIC_VISIBLE_MS;
    expect(visibleEdges(es, chans, activity, late, 'ed').map((e) => e.id)).toEqual(['es', 'ed']);
    expect(visibleEdges(es, chans, activity, late, null, 'y').map((e) => e.id)).toEqual(['es', 'ed']);
    expect(visibleEdges(es, chans, activity, late, null, 'other').map((e) => e.id)).toEqual(['es']);
  });
});

describe('planPortMerge', () => {
  it('merges the dragged port into the target port of the same group only', () => {
    expect(planPortMerge(portNodeId('g', 'a'), portNodeId('g', 'b'))).toEqual({ keep: 'b', drop: 'a' });
    expect(planPortMerge(portNodeId('g', 'a'), portNodeId('h', 'b'))).toBeNull();
    expect(planPortMerge(portNodeId('g', 'a'), portNodeId('g', 'a'))).toBeNull();
    expect(planPortMerge('x', portNodeId('g', 'a'))).toBeNull();
  });
});
