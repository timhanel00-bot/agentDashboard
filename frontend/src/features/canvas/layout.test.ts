import { describe, expect, it } from 'vitest';
import type { AgentNode, Edge, GraphNode, GroupNode } from '../../api/types';
import {
  FRAME_MIN,
  FRAME_PAD,
  PORT_GAP,
  frameRect,
  layoutHierarchy,
  makeRoom,
  overlaps,
  placePorts,
  spreadAlong,
  type DerivedPort,
  type Rect,
} from './layout';

const agent = (id: string, parent: string | null, x: number, y: number) =>
  ({ id, kind: 'agent', name: id, parent, position: { x, y }, preset: null, options: {} }) as unknown as AgentNode;
const group = (id: string, parent: string | null, x: number, y: number) =>
  ({ id, kind: 'group', name: id, parent, position: { x, y }, skills: [] }) as unknown as GroupNode;
const byId = (...nodes: GraphNode[]) => Object.fromEntries(nodes.map((n) => [n.id, n]));
const port = (channel: string): DerivedPort => ({ group: 'g', channel, channelName: channel, connected: true });

describe('frame sizing', () => {
  it('pads the members, keeps a minimum size and grows for many ports', () => {
    const content: Rect = { x: 30, y: 60, width: 800, height: 300 };
    expect(frameRect(content, 0)).toEqual({
      x: 30 - FRAME_PAD.x,
      y: 60 - FRAME_PAD.top,
      width: 800 + 2 * FRAME_PAD.x,
      height: 300 + FRAME_PAD.top + FRAME_PAD.bottom,
    });
    const small = frameRect({ x: 0, y: 0, width: 50, height: 20 }, 0);
    expect(small.width).toBe(FRAME_MIN.width);
    expect(small.height).toBe(FRAME_MIN.height);
    // The small frame stays centred on its member.
    expect(small.x + small.width / 2).toBe(25);
    const many = frameRect({ x: 0, y: 0, width: 50, height: 20 }, 20);
    expect(many.height).toBeGreaterThanOrEqual(9 * PORT_GAP.vertical);
  });

  it('sizes an open group around its members, and an open nested group around its own', () => {
    const nodes = byId(group('g', null, 0, 0), agent('a', 'g', 30, 60), group('h', 'g', 620, 60), agent('b', 'h', 30, 60), agent('c', 'h', 320, 60));
    const l = layoutHierarchy({ nodes, edges: [], channels: {}, expanded: new Set(['g', 'h']) });
    const inside = (outer: Rect, inner: Rect) =>
      inner.x >= outer.x && inner.y >= outer.y && inner.x + inner.width <= outer.x + outer.width && inner.y + inner.height <= outer.y + outer.height;
    expect(inside(l.rects.h, l.rects.b)).toBe(true);
    expect(inside(l.rects.h, l.rects.c)).toBe(true);
    expect(inside(l.rects.g, l.rects.h)).toBe(true);
    expect(inside(l.rects.g, l.rects.a)).toBe(true);
    // Members keep their stored places relative to the group's card position.
    expect(l.frames.g.anchor).toEqual({ x: 0, y: 0 });
    expect(l.rects.a).toMatchObject({ x: 30, y: 60 });
    expect(overlaps(l.rects.a, l.rects.h)).toBe(false);
  });
});

describe('neighbours giving way', () => {
  const nodes = byId(
    group('g', null, 0, 0),
    agent('m1', 'g', 30, 60),
    agent('m2', 'g', 320, 60),
    agent('m3', 'g', 30, 230),
    agent('right', null, 300, 0),
    agent('below', null, 0, 200),
    agent('far', null, 3000, 3000),
    agent('left', null, -500, 0),
  );
  const closed = layoutHierarchy({ nodes, edges: [], channels: {}, expanded: new Set() });
  const open = layoutHierarchy({ nodes, edges: [], channels: {}, expanded: new Set(['g']) });

  it('moves only the neighbours under the open frame, clear of it', () => {
    for (const id of ['right', 'below']) {
      expect(overlaps(open.rects[id], open.rects.g)).toBe(false);
      expect(open.rects[id]).not.toEqual(closed.rects[id]);
    }
    expect(open.rects.far).toEqual(closed.rects.far);
    expect(open.rects.left).toEqual(closed.rects.left);
    // They take the nearest free spot: they do not travel far.
    for (const id of ['right', 'below']) {
      const moved = Math.hypot(open.rects[id].x - closed.rects[id].x, open.rects[id].y - closed.rects[id].y);
      expect(moved).toBeLessThan(open.rects.g.width + open.rects.g.height);
    }
  });

  it('puts them back when the frame closes, without touching stored positions', () => {
    expect(closed.rects.right).toMatchObject({ x: 300, y: 0 });
    expect(closed.rects.below).toMatchObject({ x: 0, y: 200 });
    expect(nodes.right.position).toEqual({ x: 300, y: 0 });
  });

  it('keeps two open frames apart and pushes a card out of the way of a moved one', () => {
    const r = (x: number, y: number, w = 100, h = 100): Rect => ({ x, y, width: w, height: h });
    const offsets = makeRoom(
      [
        { id: 'f1', card: r(0, 0), body: r(0, 0, 600, 400), open: true },
        { id: 'f2', card: r(300, 0), body: r(300, 0, 600, 400), open: true },
        { id: 'c', card: r(200, 500), body: r(200, 500), open: false },
      ],
      40,
    );
    expect(offsets.f1).toEqual({ x: 0, y: 0 });
    const f2 = r(300 + offsets.f2.x, offsets.f2.y, 600, 400);
    expect(overlaps(f2, r(0, 0, 600, 400))).toBe(false);
    const c = r(200 + offsets.c.x, 500 + offsets.c.y);
    expect(overlaps(c, f2) || overlaps(c, r(0, 0, 600, 400))).toBe(false);
    // Fanned stacks stay as they are when no frame is involved.
    const stack = makeRoom([
      { id: 'a', card: r(0, 0), body: r(0, 0), open: false },
      { id: 'b', card: r(36, 36), body: r(36, 36), open: false },
    ]);
    expect(stack).toEqual({ a: { x: 0, y: 0 }, b: { x: 0, y: 0 } });
  });
});

describe('ports on the border', () => {
  const frame: Rect = { x: 0, y: 0, width: 800, height: 400 };

  it('puts each port on the side facing the outer end of its channel', () => {
    const placed = placePorts(frame, [
      { port: port('l'), toward: { x: -500, y: 200 } },
      { port: port('r'), toward: { x: 1500, y: 100 } },
      { port: port('t'), toward: { x: 600, y: -900 } },
      { port: port('b'), toward: { x: 400, y: 1400 } },
    ]);
    expect(placed.map((p) => p.side)).toEqual(['left', 'right', 'top', 'bottom']);
    const [l, r, t, b] = placed.map((p) => p.rect);
    // Centred on the border line.
    expect(l.x + l.width / 2).toBe(0);
    expect(r.x + r.width / 2).toBe(800);
    expect(t.y + t.height / 2).toBe(0);
    expect(b.y + b.height / 2).toBe(400);
    // Level with the outer end where the side allows.
    expect(r.y + r.height / 2).toBe(100);
  });

  it('keeps ports of several channels on one side apart and in the order of their outer ends', () => {
    const placed = placePorts(
      frame,
      ['a', 'b', 'c'].map((c, i) => ({ port: port(c), toward: { x: -300, y: 200 - i } })),
    );
    expect(placed.every((p) => p.side === 'left')).toBe(true);
    const ys = placed.map((p) => p.rect.y);
    // c has the highest outer end, so it is on top.
    expect(ys[2]).toBeLessThan(ys[1]);
    expect(ys[1]).toBeLessThan(ys[0]);
    expect(ys[0] - ys[1]).toBeGreaterThanOrEqual(PORT_GAP.vertical);
  });

  it('spreads along a side within its span', () => {
    expect(spreadAlong([10, 10, 10], { lo: 0, hi: 100, gap: 30 })).toEqual([10, 40, 70]);
    expect(spreadAlong([95, 95], { lo: 0, hi: 100, gap: 30 })).toEqual([70, 100]);
  });

  it('places the ports of open groups toward their outer ends in the whole hierarchy', () => {
    const nodes = byId(group('g', null, 0, 0), agent('a', 'g', 30, 60), agent('x', null, -800, 0), agent('y', null, 1200, 0));
    const edges = [
      { id: 'e1', channel: 'c1', scope: null, a: { node: 'x' }, b: { node: 'g' } },
      { id: 'e2', channel: 'c2', scope: null, a: { node: 'g' }, b: { node: 'y' } },
    ] as Edge[];
    const l = layoutHierarchy({ nodes, edges, channels: {}, expanded: new Set(['g']) });
    expect(l.frames.g.ports.map((p) => [p.port.channel, p.side])).toEqual([
      ['c1', 'left'],
      ['c2', 'right'],
    ]);
  });
});
