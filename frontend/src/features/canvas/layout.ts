/**
 * Hierarchy layout (PLAN 11.8): the whole network on one canvas, with expanded groups drawn as
 * frames around their members, ports on the frame borders, and neighbours giving way.
 *
 * Positions of members are stored relative to their group. An expanded group's members are
 * placed relative to the group's displayed card position (its "anchor"), so the frame opens
 * where the card stands and a member keeps its place when another member moves.
 *
 * Room: siblings that would lie under an open frame are pushed out of its way (`makeRoom`);
 * stored positions never change, and closing the frame lets them return.
 *
 * Pure functions only, unit tested in layout.test.ts.
 */
import type { AgentNode, Channel, Edge, GraphNode, GroupNode } from '../../api/types';

export type Scope = string | null;

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface XY {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

/** Card sizes used before React Flow has measured a node. */
export const AGENT_SIZE: Size = { width: 224, height: 92 };
export const CENTRAL_SIZE: Size = { width: 260, height: 108 };
export const GROUP_SIZE: Size = { width: 240, height: 112 };
export const PORT_SIZE: Size = { width: 120, height: 32 };

/** Frame padding: wide at the sides so ports straddling the border leave the members free. */
export const FRAME_PAD = { x: 92, top: 64, bottom: 68 };
export const FRAME_MIN: Size = { width: 440, height: 240 };
/** Distance between port centres along a side, and from a corner to the first port. */
export const PORT_GAP = { vertical: 54, horizontal: 140 };
const PORT_MARGIN = 40;
/** The top border holds the frame's title bar on its left part. */
export const FRAME_HEAD_WIDTH = 300;
/** Air kept between an open frame (with its ports) and the neighbours that gave way. */
export const ROOM_MARGIN = 72;

export function isCentral(node: GraphNode): boolean {
  return node.kind === 'agent' && node.preset === 'orchestrator';
}

export function sizeOf(node: GraphNode): Size {
  if (node.kind === 'group') return GROUP_SIZE;
  return isCentral(node) ? CENTRAL_SIZE : AGENT_SIZE;
}

// ---------------------------------------------------------------- geometry

export function rectOf(position: XY, size: Size): Rect {
  return {
    x: position.x,
    y: position.y,
    width: size.width,
    height: size.height,
  };
}

export function boundsOf(rects: Rect[]): Rect | null {
  if (!rects.length) return null;
  const x1 = Math.min(...rects.map((r) => r.x));
  const y1 = Math.min(...rects.map((r) => r.y));
  const x2 = Math.max(...rects.map((r) => r.x + r.width));
  const y2 = Math.max(...rects.map((r) => r.y + r.height));
  return { x: x1, y: y1, width: x2 - x1, height: y2 - y1 };
}

export function contains(rect: Rect, point: XY): boolean {
  return point.x >= rect.x && point.x <= rect.x + rect.width && point.y >= rect.y && point.y <= rect.y + rect.height;
}

export function centerOf(rect: Rect): XY {
  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
}

export function overlaps(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}

function translate(rect: Rect, by: XY): Rect {
  return { ...rect, x: rect.x + by.x, y: rect.y + by.y };
}

function grow(rect: Rect, dx: number, dy: number): Rect {
  return {
    x: rect.x - dx,
    y: rect.y - dy,
    width: rect.width + 2 * dx,
    height: rect.height + 2 * dy,
  };
}

// ---------------------------------------------------------------- hierarchy

export function childrenOf(nodes: GraphNode[], scope: Scope): GraphNode[] {
  return nodes.filter((n) => (n.parent ?? null) === scope);
}

/** Group ids from the outermost down to the node's parent. */
export function ancestorsOf(nodes: Record<string, GraphNode>, id: string | null): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  let current = id ? nodes[id]?.parent : null;
  while (current && !seen.has(current) && nodes[current]) {
    seen.add(current);
    out.unshift(current);
    current = nodes[current].parent ?? null;
  }
  return out;
}

/** The node and everything inside it. */
export function descendantsOf(nodes: GraphNode[], id: string): Set<string> {
  const out = new Set<string>([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const n of nodes) {
      if (n.parent && out.has(n.parent) && !out.has(n.id)) {
        out.add(n.id);
        grew = true;
      }
    }
  }
  return out;
}

/** All agents inside a node (itself if it is an agent). */
export function agentsWithin(nodes: GraphNode[], id: string): AgentNode[] {
  const inside = descendantsOf(nodes, id);
  return nodes.filter((n): n is AgentNode => n.kind === 'agent' && inside.has(n.id));
}

// ---------------------------------------------------------------- ports

export interface DerivedPort {
  group: string;
  channel: string;
  channelName: string;
  /** At least one edge inside the group attaches to this port. */
  connected: boolean;
}

/**
 * Ports of a group, derived from the edges the same way the backend does (PLAN 3): a port
 * exists for channel C when an edge in the group's parent scope attaches C to the group.
 */
export function derivePorts(
  group: GroupNode,
  edges: Edge[],
  channels: Record<string, Channel>,
  /** Every edge, also the faded dynamic ones: a port whose inner edge is only hidden still has a receiver. */
  allEdges: Edge[] = edges,
): DerivedPort[] {
  const parent = group.parent ?? null;
  const order: string[] = [];
  for (const e of edges) {
    if ((e.scope ?? null) !== parent) continue;
    const touches = [e.a, e.b].some((ep) => 'node' in ep && ep.node === group.id);
    if (touches && !order.includes(e.channel)) order.push(e.channel);
  }
  return order.map((cid) => ({
    group: group.id,
    channel: cid,
    channelName: channels[cid]?.name ?? '?',
    connected: allEdges.some((e) => (e.scope ?? null) === group.id && [e.a, e.b].some((ep) => 'port' in ep && ep.port === cid)),
  }));
}

// ---------------------------------------------------------------- frames and ports

/** Display positions: nodes stacked on the exact same spot are fanned out (not saved). */
export function spreadOverlaps(nodes: GraphNode[]): Record<string, XY> {
  const taken = new Map<string, number>();
  const out: Record<string, XY> = {};
  for (const n of nodes) {
    const key = `${Math.round(n.position.x)}:${Math.round(n.position.y)}`;
    const k = taken.get(key) ?? 0;
    taken.set(key, k + 1);
    out[n.id] = { x: n.position.x + k * 36, y: n.position.y + k * 36 };
  }
  return out;
}

/**
 * The frame of an open group, in the group's own coordinates: the members' bounds plus padding,
 * at least the minimum size, and tall enough for its ports on the two side borders.
 */
export function frameRect(content: Rect | null, portCount: number): Rect {
  const inner = content ?? {
    x: 0,
    y: 0,
    width: AGENT_SIZE.width,
    height: AGENT_SIZE.height,
  };
  let frame: Rect = {
    x: inner.x - FRAME_PAD.x,
    y: inner.y - FRAME_PAD.top,
    width: inner.width + 2 * FRAME_PAD.x,
    height: inner.height + FRAME_PAD.top + FRAME_PAD.bottom,
  };
  const minHeight = Math.max(FRAME_MIN.height, (Math.ceil(portCount / 2) - 1) * PORT_GAP.vertical + 2 * PORT_MARGIN + 40);
  if (frame.width < FRAME_MIN.width) frame = grow(frame, (FRAME_MIN.width - frame.width) / 2, 0);
  if (frame.height < minHeight) frame = { ...frame, height: minHeight };
  return frame;
}

/** The space a frame takes with its ports sticking out of the side borders. */
export function frameReach(frame: Rect): Rect {
  return grow(frame, PORT_SIZE.width / 2, PORT_SIZE.height / 2);
}

export type Side = 'left' | 'right' | 'top' | 'bottom';

export interface PlacedPort {
  port: DerivedPort;
  side: Side;
  rect: Rect;
}

interface SideSpan {
  lo: number;
  hi: number;
  gap: number;
}

function spanOf(frame: Rect, side: Side): SideSpan {
  if (side === 'left' || side === 'right') {
    return {
      lo: frame.y + PORT_MARGIN + 16,
      hi: frame.y + frame.height - PORT_MARGIN,
      gap: PORT_GAP.vertical,
    };
  }
  const lo = frame.x + (side === 'top' ? FRAME_HEAD_WIDTH : PORT_MARGIN) + PORT_SIZE.width / 2;
  return {
    lo,
    hi: frame.x + frame.width - PORT_MARGIN - PORT_SIZE.width / 2,
    gap: PORT_GAP.horizontal,
  };
}

function capacity(span: SideSpan): number {
  return span.hi < span.lo ? 0 : Math.floor((span.hi - span.lo) / span.gap) + 1;
}

/** Positions along one side: as close to the ideal coordinates as the gap allows, in order. */
export function spreadAlong(ideal: number[], span: SideSpan): number[] {
  const out = ideal.map((v) => Math.min(Math.max(v, span.lo), span.hi));
  for (let i = 1; i < out.length; i++) out[i] = Math.max(out[i], out[i - 1] + span.gap);
  if (out.length && out[out.length - 1] > span.hi) {
    out[out.length - 1] = span.hi;
    for (let i = out.length - 2; i >= 0; i--) out[i] = Math.min(out[i], out[i + 1] - span.gap);
  }
  return out;
}

/**
 * Ports on the border of a frame, each on the side facing the outer end of its channel and
 * ordered along that side like their outer ends, so the outer edges do not cross each other or
 * the frame. A side that is full passes ports on to the next best side.
 */
export function placePorts(frame: Rect, items: { port: DerivedPort; toward: XY | null }[]): PlacedPort[] {
  const c = centerOf(frame);
  const spans: Record<Side, SideSpan> = {
    left: spanOf(frame, 'left'),
    right: spanOf(frame, 'right'),
    top: spanOf(frame, 'top'),
    bottom: spanOf(frame, 'bottom'),
  };
  const free: Record<Side, number> = {
    left: capacity(spans.left),
    right: capacity(spans.right),
    top: capacity(spans.top),
    bottom: capacity(spans.bottom),
  };
  const bySide: Record<Side, { port: DerivedPort; ideal: number }[]> = {
    left: [],
    right: [],
    top: [],
    bottom: [],
  };
  for (const { port, toward } of items) {
    const t = toward ?? { x: frame.x - 1000, y: c.y };
    const nx = (t.x - c.x) / (frame.width / 2);
    const ny = (t.y - c.y) / (frame.height / 2);
    const h: Side = nx < 0 ? 'left' : 'right';
    const v: Side = ny < 0 ? 'top' : 'bottom';
    const order: Side[] =
      Math.abs(nx) >= Math.abs(ny)
        ? [h, v, h === 'left' ? 'right' : 'left', v === 'top' ? 'bottom' : 'top']
        : [v, h, v === 'top' ? 'bottom' : 'top', h === 'left' ? 'right' : 'left'];
    const side = order.find((s) => free[s] > 0) ?? h;
    free[side]--;
    bySide[side].push({
      port,
      ideal: side === 'left' || side === 'right' ? t.y : t.x,
    });
  }
  const out: PlacedPort[] = [];
  for (const side of ['left', 'right', 'top', 'bottom'] as Side[]) {
    const list = bySide[side].sort((a, b) => a.ideal - b.ideal);
    const at = spreadAlong(
      list.map((p) => p.ideal),
      spans[side],
    );
    list.forEach((p, i) => {
      const { width: pw, height: ph } = PORT_SIZE;
      const rect =
        side === 'left'
          ? { x: frame.x - pw / 2, y: at[i] - ph / 2, width: pw, height: ph }
          : side === 'right'
            ? {
                x: frame.x + frame.width - pw / 2,
                y: at[i] - ph / 2,
                width: pw,
                height: ph,
              }
            : side === 'top'
              ? {
                  x: at[i] - pw / 2,
                  y: frame.y - ph / 2,
                  width: pw,
                  height: ph,
                }
              : {
                  x: at[i] - pw / 2,
                  y: frame.y + frame.height - ph / 2,
                  width: pw,
                  height: ph,
                };
      out.push({ port: p.port, side, rect });
    });
  }
  // Keep the order of the input, so ids and rendering are stable.
  return items.map((it) => out.find((p) => p.port === it.port)!);
}

// ---------------------------------------------------------------- room

/** A sibling in a scope: its stored card, and the space it takes when shown (frame or card). */
export interface Body {
  id: string;
  /** The card at its stored position. */
  card: Rect;
  /** What it occupies when drawn at its stored position: the card, or the open frame with its
   * ports (relative offsets kept as the body moves). */
  body: Rect;
  open: boolean;
}

/**
 * Room for open frames (PLAN 11.8): every sibling keeps its stored place unless it would lie
 * under an open frame or under a sibling that already had to move; then it takes the nearest
 * free spot. Open frames are placed first (they open where their card stands), then the other
 * siblings, nearest to a frame first, so the making of room spreads outwards. Returns the
 * displayed offset of each body from its stored place. Without open frames nothing moves, and
 * cards that overlap as stored (a fanned stack) stay so.
 */
export function makeRoom(bodies: Body[], gap = ROOM_MARGIN, cardGap = 24): Record<string, XY> {
  const offsets: Record<string, XY> = Object.fromEntries(bodies.map((b) => [b.id, { x: 0, y: 0 }]));
  const frames = bodies.filter((b) => b.open);
  if (!frames.length) return offsets;
  const distance = (r: Rect) =>
    Math.min(
      ...frames.map((f) => {
        const dx = Math.max(f.body.x - (r.x + r.width), r.x - (f.body.x + f.body.width), 0);
        const dy = Math.max(f.body.y - (r.y + r.height), r.y - (f.body.y + f.body.height), 0);
        return Math.hypot(dx, dy);
      }),
    );
  const order = [
    ...frames.sort((a, b) => a.card.y - b.card.y || a.card.x - b.card.x),
    ...bodies
      .filter((b) => !b.open)
      .map((b) => ({ b, d: distance(b.body) }))
      .sort((p, q) => p.d - q.d || p.b.card.y - q.b.card.y || p.b.card.x - q.b.card.x)
      .map((p) => p.b),
  ];
  const placed: { b: Body; r: Rect; moved: boolean }[] = [];
  const space = (p: { b: Body }, b: Body) => (p.b.open || b.open ? gap : cardGap);
  const clash = (r: Rect, b: Body, moving: boolean) =>
    placed.some(
      (p) =>
        (moving || p.b.open || p.moved) &&
        overlaps(grow(p.r, space(p, b) / 2, space(p, b) / 2), grow(r, space(p, b) / 2, space(p, b) / 2)),
    );
  for (const b of order) {
    let r = b.body;
    if (clash(r, b, false)) {
      const xs = [r.x];
      const ys = [r.y];
      for (const p of placed) {
        const g = space(p, b);
        xs.push(p.r.x + p.r.width + g, p.r.x - g - r.width);
        ys.push(p.r.y + p.r.height + g, p.r.y - g - r.height);
      }
      let best: Rect | null = null;
      let bestD = Infinity;
      for (const x of xs) {
        for (const y of ys) {
          const d = Math.hypot(x - r.x, y - r.y);
          if (d >= bestD) continue;
          const c = { ...r, x, y };
          if (!clash(c, b, true)) {
            best = c;
            bestD = d;
          }
        }
      }
      if (best) r = best;
    }
    offsets[b.id] = { x: r.x - b.body.x, y: r.y - b.body.y };
    placed.push({ b, r, moved: r.x !== b.body.x || r.y !== b.body.y });
  }
  return offsets;
}

// ---------------------------------------------------------------- the whole hierarchy

export interface FrameBox {
  group: string;
  /** 0 for a frame at the top level. */
  depth: number;
  /** Absolute frame rectangle. */
  rect: Rect;
  /** Absolute origin of the members' stored positions (the group's displayed card position). */
  anchor: XY;
  ports: PlacedPort[];
}

export interface HierarchyLayout {
  /** Visible graph nodes, every parent before its members. */
  order: string[];
  /** Absolute rectangle of each visible node: its card, or its frame when open. */
  rects: Record<string, Rect>;
  /** Scope each visible node is drawn in (an open group or null). */
  parentOf: Record<string, Scope>;
  /** Open and visible groups. */
  frames: Record<string, FrameBox>;
}

export interface LayoutInput {
  nodes: Record<string, GraphNode>;
  edges: Edge[];
  /** Every edge, also hidden ones (default: `edges`); only for whether a port has a receiver. */
  allEdges?: Edge[];
  channels: Record<string, Channel>;
  expanded: ReadonlySet<string>;
  /** Measured card sizes by node id (React Flow), else the defaults. */
  sizes?: Record<string, Size>;
}

export const scopeKey = (scope: Scope): string => scope ?? '';

interface LocalScope {
  /** Displayed position of each child, relative to the scope's anchor. */
  pos: Record<string, XY>;
  /** Rect of each child relative to the anchor: card, or frame when open. */
  rect: Record<string, Rect>;
  /** Space each child takes (frames with their ports), for the enclosing frame. */
  reach: Rect[];
}

/** Lay out every node visible with the given groups expanded. */
export function layoutHierarchy(input: LayoutInput): HierarchyLayout {
  const all = Object.values(input.nodes);
  const kids = new Map<string, GraphNode[]>();
  for (const n of all) {
    const k = scopeKey(n.parent ?? null);
    if (n.parent && !input.nodes[n.parent]) continue; // orphan of a deleted group
    kids.set(k, [...(kids.get(k) ?? []), n]);
  }
  // The orchestrator first, so it is drawn under later cards and anchors the layout.
  for (const list of kids.values()) list.sort((a, b) => Number(isCentral(b)) - Number(isCentral(a)));
  const size = (n: GraphNode): Size => input.sizes?.[n.id] ?? sizeOf(n);
  const portsOf = new Map<string, DerivedPort[]>();
  const ports = (g: GroupNode) => {
    if (!portsOf.has(g.id)) portsOf.set(g.id, derivePorts(g, input.edges, input.channels, input.allEdges));
    return portsOf.get(g.id)!;
  };
  const open = (n: GraphNode): n is GroupNode => n.kind === 'group' && input.expanded.has(n.id);

  const locals = new Map<string, LocalScope>();
  const local = (scope: Scope, path: Set<string>): LocalScope => {
    const key = scopeKey(scope);
    const cached = locals.get(key);
    if (cached) return cached;
    const children = kids.get(key) ?? [];
    const base = spreadOverlaps(children);
    const frames: Record<string, Rect> = {};
    const bodies: Body[] = [];
    for (const c of children) {
      const card = rectOf(base[c.id], size(c));
      if (open(c) && !path.has(c.id)) {
        const inner = local(c.id, new Set([...path, c.id]));
        const frame = frameRect(boundsOf(inner.reach), ports(c).length);
        frames[c.id] = frame;
        bodies.push({
          id: c.id,
          card,
          body: translate(frameReach(frame), base[c.id]),
          open: true,
        });
      } else {
        bodies.push({ id: c.id, card, body: card, open: false });
      }
    }
    const offsets = makeRoom(bodies);
    const out: LocalScope = { pos: {}, rect: {}, reach: [] };
    for (const c of children) {
      const p = {
        x: base[c.id].x + offsets[c.id].x,
        y: base[c.id].y + offsets[c.id].y,
      };
      out.pos[c.id] = p;
      const frame = frames[c.id];
      out.rect[c.id] = frame ? translate(frame, p) : rectOf(p, size(c));
      out.reach.push(frame ? translate(frameReach(frame), p) : out.rect[c.id]);
    }
    locals.set(key, out);
    return out;
  };

  const layout: HierarchyLayout = {
    order: [],
    rects: {},
    parentOf: {},
    frames: {},
  };
  const place = (scope: Scope, anchor: XY, depth: number, path: Set<string>) => {
    const here = local(scope, path);
    for (const c of kids.get(scopeKey(scope)) ?? []) {
      layout.order.push(c.id);
      layout.parentOf[c.id] = scope;
      layout.rects[c.id] = translate(here.rect[c.id], anchor);
      if (open(c) && !path.has(c.id)) {
        const at = {
          x: anchor.x + here.pos[c.id].x,
          y: anchor.y + here.pos[c.id].y,
        };
        layout.frames[c.id] = {
          group: c.id,
          depth,
          rect: layout.rects[c.id],
          anchor: at,
          ports: [],
        };
        place(c.id, at, depth + 1, new Set([...path, c.id]));
      }
    }
  };
  place(null, { x: 0, y: 0 }, 0, new Set());

  // Ports, outermost frames first: an inner frame's port may face a port of its parent frame.
  for (const id of layout.order) {
    const box = layout.frames[id];
    if (!box) continue;
    const g = input.nodes[id] as GroupNode;
    const parent = g.parent ?? null;
    const items = ports(g).map((port) => {
      const ends: XY[] = [];
      for (const e of input.edges) {
        if ((e.scope ?? null) !== parent || e.channel !== port.channel) continue;
        const [mine, other] =
          'node' in e.a && e.a.node === id ? [e.a, e.b] : 'node' in e.b && e.b.node === id ? [e.b, e.a] : [null, null];
        if (!mine || !other) continue;
        if ('node' in other) {
          const r = layout.rects[other.node];
          if (r) ends.push(centerOf(r));
        } else if (parent) {
          const outer = layout.frames[parent]?.ports.find((p) => p.port.channel === other.port);
          if (outer) ends.push(centerOf(outer.rect));
        }
      }
      const toward = ends.length
        ? {
            x: ends.reduce((s, p) => s + p.x, 0) / ends.length,
            y: ends.reduce((s, p) => s + p.y, 0) / ends.length,
          }
        : null;
      return { port, toward };
    });
    box.ports = placePorts(box.rect, items);
  }
  return layout;
}

/** Absolute origin of a scope's stored positions. */
export function anchorOf(layout: HierarchyLayout, scope: Scope): XY {
  return scope ? (layout.frames[scope]?.anchor ?? { x: 0, y: 0 }) : { x: 0, y: 0 };
}

/**
 * The top-left nearest to `abs` where a card of `size` lies clear of the other nodes shown in
 * `scope` (cards, and open frames with their ports), so a new or moved card never lands on top
 * of a sibling. `exclude` is the node being moved.
 */
export function freeSpotNear(
  layout: HierarchyLayout,
  scope: Scope,
  abs: XY,
  size: Size,
  exclude: Set<string> = new Set(),
  gap = 24,
): XY {
  const others = layout.order
    .filter((id) => layout.parentOf[id] === scope && !exclude.has(id))
    .map((id) => (layout.frames[id] ? frameReach(layout.rects[id]) : layout.rects[id]));
  const clash = (r: Rect) => others.some((o) => overlaps(grow(o, gap / 2, gap / 2), grow(r, gap / 2, gap / 2)));
  if (!clash(rectOf(abs, size))) return abs;
  const xs = [abs.x, ...others.flatMap((o) => [o.x + o.width + gap, o.x - gap - size.width])];
  const ys = [abs.y, ...others.flatMap((o) => [o.y + o.height + gap, o.y - gap - size.height])];
  let best = abs;
  let bestD = Infinity;
  for (const x of xs) {
    for (const y of ys) {
      const d = Math.hypot(x - abs.x, y - abs.y);
      if (d < bestD && !clash(rectOf({ x, y }, size))) {
        best = { x, y };
        bestD = d;
      }
    }
  }
  return best;
}

/**
 * The stored position (relative to `scope`) of a card shown with its top-left at `abs`. A card
 * dropped in free space stays where it was dropped while the frames around it are open.
 */
export function toStored(layout: HierarchyLayout, scope: Scope, abs: XY): XY {
  const a = anchorOf(layout, scope);
  return { x: abs.x - a.x, y: abs.y - a.y };
}
