/**
 * Pure canvas logic: the React Flow nodes and edges for the whole hierarchy (PLAN 11.8), what a
 * drop means, and how a drawn connection becomes graph edges. No React and no API calls here,
 * so it is unit tested. The geometry is in layout.ts.
 */
import type { Edge as FlowEdge, Node as FlowNode } from '@xyflow/react';
import type { AgentNode, Channel, Edge, Endpoint, GraphNode, GroupNode } from '../../api/types';
import {
  agentsWithin,
  ancestorsOf,
  childrenOf,
  contains,
  derivePorts,
  descendantsOf,
  freeSpotNear,
  isCentral,
  layoutHierarchy,
  toStored,
  type DerivedPort,
  type HierarchyLayout,
  type Rect,
  type Scope,
  type Side,
  type Size,
  type XY,
} from './layout';

export {
  agentsWithin,
  ancestorsOf,
  AGENT_SIZE,
  boundsOf,
  CENTRAL_SIZE,
  centerOf,
  childrenOf,
  contains,
  derivePorts,
  GROUP_SIZE,
  isCentral,
  layoutHierarchy,
  PORT_SIZE,
  rectOf,
  sizeOf,
  spreadOverlaps,
} from './layout';
export type { DerivedPort, HierarchyLayout, Rect, Scope, XY } from './layout';

// ---------------------------------------------------------------- ids

export const PORT_PREFIX = 'port:';

/** Flow node id of the port of `group` for `channel`. */
export function portNodeId(group: string, channel: string): string {
  return `${PORT_PREFIX}${group}:${channel}`;
}

export function isPortNodeId(id: string): boolean {
  return id.startsWith(PORT_PREFIX);
}

export function parsePortId(id: string): { group: string; channel: string } | null {
  if (!isPortNodeId(id)) return null;
  const rest = id.slice(PORT_PREFIX.length);
  const i = rest.indexOf(':');
  return i < 0 ? null : { group: rest.slice(0, i), channel: rest.slice(i + 1) };
}

// ---------------------------------------------------------------- scope and hierarchy

/** Groups from the top level down to `scope` (empty at the top level). */
export function breadcrumbs(nodes: Record<string, GraphNode>, scope: Scope): GroupNode[] {
  if (!scope || nodes[scope]?.kind !== 'group') return [];
  return [...ancestorsOf(nodes, scope), scope].map((id) => nodes[id] as GroupNode);
}

/** The innermost visible open group holding the node (the node itself when it is one). */
export function focusScope(nodes: Record<string, GraphNode>, expanded: ReadonlySet<string>, id: string | null): Scope {
  if (!id || !nodes[id]) return null;
  const chain = [...ancestorsOf(nodes, id), id];
  let focus: Scope = null;
  for (const g of chain) {
    if (nodes[g]?.kind !== 'group' || !expanded.has(g)) break;
    focus = g;
  }
  return focus;
}

// ---------------------------------------------------------------- flow nodes

export interface PresetLook {
  icon?: string | null;
  colour?: string | null;
  logo?: string | null;
  name?: string;
}

export type DropMode = 'stack' | 'into';

export interface AgentCardData extends Record<string, unknown> {
  node: AgentNode;
  central: boolean;
  look?: PresetLook;
  attention: number;
  dropMode: DropMode | null;
}

export interface GroupCardData extends Record<string, unknown> {
  node: GroupNode;
  members: AgentNode[];
  childCount: number;
  ports: number;
  attention: number;
  dropMode: DropMode | null;
}

export interface PortData extends Record<string, unknown> {
  port: DerivedPort;
  side: Side;
}

export interface FrameData extends Record<string, unknown> {
  group: GroupNode;
  depth: number;
  childCount: number;
  ports: number;
  attention: number;
  /** Something dragged over the frame would move into this group. */
  dropMode: DropMode | null;
  /** A member is being dragged out: releasing moves it out. */
  leaving: boolean;
}

export type AgentFlowNode = FlowNode<AgentCardData, 'agent'>;
export type GroupFlowNode = FlowNode<GroupCardData, 'group'>;
export type PortFlowNode = FlowNode<PortData, 'port'>;
export type FrameFlowNode = FlowNode<FrameData, 'frame'>;
export type CanvasNode = AgentFlowNode | GroupFlowNode | PortFlowNode | FrameFlowNode;

/** Stacking order (React Flow's manual z-index mode): frames, then edges, then cards. */
export const Z = { frame: 0, edge: 40, label: 60, card: 100, selected: 1000 };

export interface SceneInput {
  nodes: Record<string, GraphNode>;
  edges: Edge[];
  /** Every edge, also hidden dynamic ones (default: `edges`). */
  allEdges?: Edge[];
  channels: Record<string, Channel>;
  expanded: ReadonlySet<string>;
  selectedId: string | null;
  /** Further selected nodes (box selection, Shift+click). */
  picked?: ReadonlySet<string>;
  presets?: Record<string, PresetLook>;
  /** Open attention items per agent id. */
  attention?: Record<string, number>;
  dropTarget?: { id: string; mode: DropMode } | null;
  /** The open group a member is being dragged out of. */
  leaving?: string | null;
  sizes?: Record<string, Size>;
}

export interface Scene {
  nodes: CanvasNode[];
  layout: HierarchyLayout;
}

/** Everything the canvas draws: the top level, and the inside of every open group. */
export function buildScene(input: SceneInput): Scene {
  const all = Object.values(input.nodes);
  const layout = layoutHierarchy(input);
  const attention = input.attention ?? {};
  const out: CanvasNode[] = [];
  const relative = (id: string): XY => {
    const r = layout.rects[id];
    const parent = layout.parentOf[id];
    const p = parent ? layout.rects[parent] : null;
    return p ? { x: r.x - p.x, y: r.y - p.y } : { x: r.x, y: r.y };
  };
  const parentId = (id: string) => layout.parentOf[id] ?? undefined;
  const attentionIn = (id: string) => agentsWithin(all, id).reduce((sum, a) => sum + (attention[a.id] ?? 0), 0);

  for (const id of layout.order) {
    const n = input.nodes[id];
    const selected = n.id === input.selectedId || Boolean(input.picked?.has(n.id));
    const drop = input.dropTarget?.id === n.id ? input.dropTarget.mode : null;
    const frame = layout.frames[id];
    if (frame && n.kind === 'group') {
      out.push({
        id: n.id,
        type: 'frame',
        parentId: parentId(id),
        position: relative(id),
        width: frame.rect.width,
        height: frame.rect.height,
        selected,
        zIndex: Z.frame + frame.depth,
        dragHandle: '.ad-frame__head',
        connectable: false,
        // The frame body lets clicks, drags and the wheel through to the pane, so panning works
        // inside a large frame; its title bar takes them.
        style: { pointerEvents: 'none' },
        data: {
          group: n,
          depth: frame.depth,
          childCount: childrenOf(all, n.id).length,
          ports: frame.ports.length,
          attention: attentionIn(n.id),
          dropMode: drop,
          leaving: input.leaving === n.id,
        },
      });
      for (const p of frame.ports) {
        out.push({
          id: portNodeId(n.id, p.port.channel),
          type: 'port',
          parentId: n.id,
          position: { x: p.rect.x - frame.rect.x, y: p.rect.y - frame.rect.y },
          width: p.rect.width,
          height: p.rect.height,
          zIndex: Z.card,
          draggable: false,
          selectable: false,
          deletable: false,
          data: { port: p.port, side: p.side },
        });
      }
      continue;
    }
    const z = selected ? Z.selected : Z.card;
    if (n.kind === 'agent') {
      out.push({
        id: n.id,
        type: 'agent',
        parentId: parentId(id),
        position: relative(id),
        selected,
        zIndex: z,
        data: {
          node: n,
          central: isCentral(n),
          look: n.preset ? input.presets?.[n.preset] : undefined,
          attention: attention[n.id] ?? 0,
          dropMode: drop,
        },
      });
    } else {
      out.push({
        id: n.id,
        type: 'group',
        parentId: parentId(id),
        position: relative(id),
        selected,
        zIndex: z,
        data: {
          node: n,
          members: agentsWithin(all, n.id),
          childCount: childrenOf(all, n.id).length,
          ports: derivePorts(n, input.edges, input.channels, input.allEdges).length,
          attention: attentionIn(n.id),
          dropMode: drop,
        },
      });
    }
  }
  return { nodes: out, layout };
}

/**
 * New scene nodes, except that nodes being dragged keep their live position, and every node keeps
 * the size React Flow measured. Without the size, React Flow treats a rebuilt node as unmeasured
 * for a frame: its edges unmount and remount, which drops edge labels being edited and makes
 * every network refresh (agent state changes, ...) flicker the edges.
 */
export function mergeDragging(prev: CanvasNode[], next: CanvasNode[]): CanvasNode[] {
  const before = new Map(prev.map((n) => [n.id, n]));
  let changed = false;
  const merged = next.map((n) => {
    const old = before.get(n.id);
    if (!old || old === n) return n;
    if (old.dragging && old.parentId === n.parentId) {
      changed = true;
      return {
        ...n,
        position: old.position,
        measured: old.measured,
        dragging: true,
      } as CanvasNode;
    }
    if (!old.measured || n.measured || old.type !== n.type) return n;
    changed = true;
    return { ...n, measured: old.measured } as CanvasNode;
  });
  return changed ? merged : next;
}

// ---------------------------------------------------------------- flow edges

export interface ChannelEdgeData extends Record<string, unknown> {
  channel: Channel | undefined;
  /** Name of the agent that opened a dynamic channel. */
  openedBy: string | null;
  /** Index among the edges between the same two endpoints, centred on 0 (for curve offsets). */
  offset: number;
  /** One end is a port marker, which already names the channel. */
  viaPort: boolean;
  /** Names of the edge's `a` (source) and `b` (target) ends, for the direction text. */
  fromName: string;
  toName: string;
  /** Messages that went over a drawn edge, and its colour (heat.ts). */
  messages?: number;
  heat?: string;
  /** Line width in px that goes with `heat`. */
  width?: number;
}

export type ChannelFlowEdge = FlowEdge<ChannelEdgeData, 'channel'>;

/** Flow node an edge endpoint is drawn at: the card, or the port of an open group. */
export function endpointFlowId(ep: Endpoint, scope: Scope, channel: string, layout: HierarchyLayout): string | null {
  if ('port' in ep) return scope && layout.frames[scope] ? portNodeId(scope, ep.port) : null;
  if (!layout.rects[ep.node]) return null;
  return layout.frames[ep.node] ? portNodeId(ep.node, channel) : ep.node;
}

function endName(ep: Endpoint, scope: Scope, nodes: Record<string, GraphNode>): string {
  if ('port' in ep) return scope ? `outside ${nodes[scope]?.name ?? 'group'}` : 'outside';
  return nodes[ep.node]?.name ?? ep.node;
}

/** Edges of every visible scope; an edge to an open group ends at that group's port. */
export function buildEdges(
  edges: Edge[],
  channels: Record<string, Channel>,
  nodes: Record<string, GraphNode>,
  layout: HierarchyLayout,
  selectedEdge: string | null = null,
): ChannelFlowEdge[] {
  const drawn: { e: Edge; source: string; target: string }[] = [];
  for (const e of edges) {
    const scope = e.scope ?? null;
    if (scope !== null && !layout.frames[scope]) continue;
    const source = endpointFlowId(e.a, scope, e.channel, layout);
    const target = endpointFlowId(e.b, scope, e.channel, layout);
    if (source && target && source !== target) drawn.push({ e, source, target });
  }
  const pairKey = (d: { source: string; target: string }) => [d.source, d.target].sort().join('|');
  const pairs = new Map<string, Edge[]>();
  for (const d of drawn) pairs.set(pairKey(d), [...(pairs.get(pairKey(d)) ?? []), d.e]);
  return drawn.map(({ e, source, target }) => {
    const siblings = pairs.get(pairKey({ source, target }))!;
    const channel = channels[e.channel];
    const opener = channel?.opened_by ? nodes[channel.opened_by] : undefined;
    const selected = e.id === selectedEdge;
    return {
      id: e.id,
      type: 'channel',
      source,
      target,
      selected,
      zIndex: selected ? Z.selected : Z.edge,
      data: {
        channel,
        openedBy: channel?.opened_by ? (opener?.name ?? channel.opened_by) : null,
        offset: siblings.indexOf(e) - (siblings.length - 1) / 2,
        viaPort: isPortNodeId(source) || isPortNodeId(target),
        fromName: endName(e.a, e.scope ?? null, nodes),
        toName: endName(e.b, e.scope ?? null, nodes),
      },
    };
  });
}

// ---------------------------------------------------------------- dynamic channels fade

/** How long a dynamic channel (opened by a coordinator or manager) stays drawn after its last
 * message. Drawn (static) channels are always shown. */
export const DYNAMIC_VISIBLE_MS = 30_000;

/** Latest message time (ms) per channel id. */
export function channelActivity(messages: Iterable<{ channel?: string | null; created_at: string }>): Record<string, number> {
  const last: Record<string, number> = {};
  for (const m of messages) {
    if (!m.channel) continue;
    const at = Date.parse(m.created_at);
    if (!Number.isNaN(at) && at > (last[m.channel] ?? 0)) last[m.channel] = at;
  }
  return last;
}

/**
 * The edges to draw: every static edge; a dynamic one only for `DYNAMIC_VISIBLE_MS` after a
 * message on its channel, or while it (or another edge of its channel), or an agent at one of its
 * ends, is selected. Otherwise a
 * busy coordinator draws a line to every node it ever talked to.
 */
export function visibleEdges(
  edges: Edge[],
  channels: Record<string, Channel>,
  activity: Record<string, number>,
  now: number,
  selectedEdge: string | null = null,
  selectedNode: string | null = null,
): Edge[] {
  const touches = (e: Edge, id: string) =>
    ('node' in e.a && e.a.node === id) || ('node' in e.b && e.b.node === id) || channels[e.channel]?.opened_by === id;
  const selectedChannel = selectedEdge ? edges.find((e) => e.id === selectedEdge)?.channel : undefined;
  return edges.filter((e) => {
    if (channels[e.channel]?.kind !== 'dynamic') return true;
    if (e.id === selectedEdge || e.channel === selectedChannel || (selectedNode && touches(e, selectedNode))) return true;
    return now - (activity[e.channel] ?? 0) < DYNAMIC_VISIBLE_MS;
  });
}

/** When the next dynamic edge fades out (ms from `now`), or null when none is pending. */
export function nextFade(
  edges: Edge[],
  channels: Record<string, Channel>,
  activity: Record<string, number>,
  now: number,
): number | null {
  let next: number | null = null;
  for (const e of edges) {
    if (channels[e.channel]?.kind !== 'dynamic') continue;
    const left = (activity[e.channel] ?? 0) + DYNAMIC_VISIBLE_MS - now;
    if (left > 0 && (next === null || left < next)) next = left;
  }
  return next;
}

// ---------------------------------------------------------------- drops

export type DropAt = { type: 'card'; id: string; kind: 'agent' | 'group' } | { type: 'scope'; scope: Scope };

/**
 * What lies under `point` for a drop: the smallest card (an agent or a closed group), else the
 * innermost open frame, else the top level. The dragged node and everything inside it are skipped.
 */
export function dropAt(
  layout: HierarchyLayout,
  nodes: Record<string, GraphNode>,
  point: XY,
  dragged: string | null = null,
): DropAt {
  const skip = dragged ? descendantsOf(Object.values(nodes), dragged) : new Set<string>();
  let card: { id: string; rect: Rect } | null = null;
  let frame: { id: string; depth: number } | null = null;
  for (const id of layout.order) {
    if (skip.has(id)) continue;
    const rect = layout.rects[id];
    if (!contains(rect, point)) continue;
    const box = layout.frames[id];
    if (box) {
      if (!frame || box.depth >= frame.depth) frame = { id, depth: box.depth };
    } else if (!card || rect.width * rect.height <= card.rect.width * card.rect.height) {
      card = { id, rect };
    }
  }
  if (card)
    return {
      type: 'card',
      id: card.id,
      kind: nodes[card.id].kind === 'group' ? 'group' : 'agent',
    };
  return { type: 'scope', scope: frame?.id ?? null };
}

/** Highlight for a drop: the card, or the open frame a node would move into. */
export function dropModeOf(at: DropAt, parent: Scope): { id: string; mode: DropMode } | null {
  if (at.type === 'card') return { id: at.id, mode: at.kind === 'group' ? 'into' : 'stack' };
  if (at.scope !== null && at.scope !== parent) return { id: at.scope, mode: 'into' };
  return null;
}

export type NodeDropAction =
  { type: 'stack'; target: string } | { type: 'move'; parent: string | null; position?: XY } | { type: 'position'; position: XY };

/**
 * What releasing a dragged node means (stacking rule, PLAN 3): onto an agent creates a group,
 * onto a closed group moves it in, into another open frame (or out of its own onto the level
 * around) moves it there at the release point, anywhere else stores the new position.
 *
 * `to` is the node's absolute top-left after the drag. The new stored position is where the node
 * is shown, relative to its scope.
 */
export function decideNodeDrop(args: { dragged: GraphNode; at: DropAt; to: XY; layout: HierarchyLayout }): NodeDropAction {
  const { dragged, at, to, layout } = args;
  if (at.type === 'card' && at.id !== dragged.id) {
    return at.kind === 'group' ? { type: 'move', parent: at.id } : { type: 'stack', target: at.id };
  }
  const parent = dragged.parent ?? null;
  const scope = at.type === 'scope' ? at.scope : parent;
  if (scope !== parent) {
    const r = layout.rects[dragged.id];
    const size = r ? { width: r.width, height: r.height } : NEW_CARD;
    const spot = freeSpotNear(layout, scope, to, size, new Set([dragged.id]));
    return { type: 'move', parent: scope, position: toStored(layout, scope, spot) };
  }
  // Stored where it is shown, so it keeps its new place even where open frames pushed it.
  return { type: 'position', position: toStored(layout, parent, to) };
}

export type PaletteDropAction =
  | { type: 'create'; parent: Scope; position: XY }
  | { type: 'create-stack'; parent: Scope; position: XY; target: string }
  | { type: 'create-into'; parent: string; position: XY };

/** Member grid of a group; mirrors `slot_position`/`free_slot` in the backend graph core. */
const SLOT_W = 290;
const SLOT_H = 170;

/** The first slot in a group that no member's card covers (positions are relative to the group). */
export function freeSlot(nodes: GraphNode[], group: string): XY {
  const taken = childrenOf(nodes, group).map((n) => n.position);
  for (let i = 0; ; i++) {
    const slot = {
      x: 30 + (i % 3) * SLOT_W,
      y: 60 + Math.floor(i / 3) * SLOT_H,
    };
    if (taken.every((p) => Math.abs(p.x - slot.x) >= SLOT_W - 40 || Math.abs(p.y - slot.y) >= SLOT_H - 40)) return slot;
  }
}

/**
 * What dropping a palette entry with its card's top-left at `topLeft` means: on an agent it
 * stacks, on a closed group it goes into the first free slot, in an open frame or on the empty
 * canvas it is created there.
 */
export function decidePaletteDrop(
  at: DropAt,
  topLeft: XY,
  layout: HierarchyLayout,
  nodes: Record<string, GraphNode>,
): PaletteDropAction {
  if (at.type === 'card') {
    if (at.kind === 'group')
      return {
        type: 'create-into',
        parent: at.id,
        position: freeSlot(Object.values(nodes), at.id),
      };
    const parent = nodes[at.id]?.parent ?? null;
    return {
      type: 'create-stack',
      parent,
      position: toStored(layout, parent, topLeft),
      target: at.id,
    };
  }
  const spot = freeSpotNear(layout, at.scope, topLeft, NEW_CARD);
  return { type: 'create', parent: at.scope, position: toStored(layout, at.scope, spot) };
}

/** Space a new card takes before it is measured (an agent card with its fold-out row). */
export const NEW_CARD: Size = { width: 224, height: 120 };

// ---------------------------------------------------------------- connections

export interface EdgeStep {
  scope: Scope;
  a: Endpoint;
  b: Endpoint;
}

export interface ConnectionPlan {
  /** Channel every step carries; null: the first step creates it and the others use its id. */
  channel: string | null;
  /** Outermost edge first, so every port exists before an inner edge attaches to it. Port
   * endpoints of new channels carry an empty channel id until the first step has made it. */
  steps: EdgeStep[];
}

/**
 * The graph edges a connection drawn between two flow nodes needs (the frontend counterpart of
 * the backend's `GraphState.connect`, which has no HTTP route): one edge in the lowest scope
 * holding both ends, plus a port edge in every group between that scope and each end. A drawn
 * end may be a port marker, which fixes the channel. Null for connections that cannot be made.
 */
export function planConnection(nodes: Record<string, GraphNode>, source: string, target: string): ConnectionPlan | null {
  if (!source || !target || source === target) return null;
  const sp = parsePortId(source);
  const tp = parsePortId(target);
  if (sp && tp) return null;
  for (const id of [source, target]) {
    const p = parsePortId(id);
    if (p ? nodes[p.group]?.kind !== 'group' : !nodes[id]) return null;
  }
  const parentOf = (id: string): Scope => parsePortId(id)?.group ?? nodes[id]?.parent ?? null;
  // The chain of an end: itself and its enclosing groups, innermost first. A port lives inside
  // its group, like a member.
  const chainOf = (id: string): string[] => {
    const p = parsePortId(id);
    const base = p ? p.group : id;
    return [...(p ? [id] : []), base, ...ancestorsOf(nodes, base).reverse()];
  };
  const a = chainOf(source);
  const b = chainOf(target);
  // A group cannot be joined to something inside it, its own ports included.
  if (a.slice(1).includes(b[0]) || b.slice(1).includes(a[0])) return null;
  const scopesB = b.map(parentOf);
  const topA = a.find((x) => scopesB.includes(parentOf(x)));
  if (topA === undefined) return null;
  const scope = parentOf(topA);
  const topB = b.find((x) => parentOf(x) === scope);
  if (topB === undefined || topA === topB) return null;
  const channel = sp?.channel ?? tp?.channel ?? null;
  const endpoint = (id: string): Endpoint => {
    const p = parsePortId(id);
    return p ? { port: p.channel } : { node: id };
  };
  // Keep a port as endpoint a, so an inner edge reads "port -> member".
  const [ea, eb] = isPortNodeId(topB) ? [topB, topA] : [topA, topB];
  const steps: EdgeStep[] = [{ scope, a: endpoint(ea), b: endpoint(eb) }];
  for (const [chain, top] of [
    [a, topA],
    [b, topB],
  ] as const) {
    const below = chain.slice(0, chain.indexOf(top)).reverse();
    for (const id of below) {
      if (isPortNodeId(id)) continue; // the drawn port itself: the outer edge reaches it
      steps.push({
        scope: parentOf(id),
        a: { port: channel ?? '' },
        b: { node: id },
      });
    }
  }
  return { channel, steps };
}

export interface PortMerge {
  keep: string;
  drop: string;
}

/** A connection drawn from one port of a group to another port of the same group: the source
 * port's channel merges into the target's. Null for anything else. */
export function planPortMerge(source: string, target: string): PortMerge | null {
  const sp = parsePortId(source);
  const tp = parsePortId(target);
  if (!sp || !tp || sp.group !== tp.group || sp.channel === tp.channel) return null;
  return { keep: tp.channel, drop: sp.channel };
}

/** A plan step with the channel filled in once it is known. */
export function withChannel(step: EdgeStep, channel: string): EdgeStep {
  const fill = (ep: Endpoint): Endpoint => ('port' in ep && !ep.port ? { port: channel } : ep);
  return { ...step, a: fill(step.a), b: fill(step.b) };
}
