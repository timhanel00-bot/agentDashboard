/**
 * Subagent nodes on the canvas (PLAN.md 11.4). A subagent hangs below its parent agent by one
 * fixed link, in the parent's scope (inside an open frame too), and moves with it. It has no
 * connection handle, cannot be dragged, and is not a graph node: the network, scopes and drops
 * never see it. Running subagents are shown; finished ones collapse into a count on a chip below
 * them, which a click expands (the newest `SHOW_FINISHED`).
 */
import { Handle, Position, type Edge as FlowEdge, type Node as FlowNode, type NodeProps } from '@xyflow/react';
import { Bot, ChevronDown, ChevronUp } from 'lucide-react';
import { memo } from 'react';
import type { GraphNode } from '../../api/types';
import { isLive, subagentsOf, type Subagent } from '../subagents/store';
import type { HierarchyLayout } from './layout';
import { Z } from './model';

export const SUB = { width: 188, height: 34, gap: 6, indent: 18, top: 12 };
export const SHOW_FINISHED = 6;

export interface SubagentCardData extends Record<string, unknown> {
  sub: Subagent;
  depth: number;
}
export interface SubagentChipData extends Record<string, unknown> {
  parent: string;
  finished: number;
  open: boolean;
}
export type SubagentFlowNode = FlowNode<SubagentCardData, 'subagent'>;
export type SubagentChipNode = FlowNode<SubagentChipData, 'subagent-chip'>;

/** Hidden anchors for the parent link; nothing can be connected here. */
function Anchor() {
  return <Handle type="target" position={Position.Top} isConnectable={false} className="ad-sub__anchor" />;
}

const STATE_LABEL: Record<Subagent['state'], string> = {
  working: 'working',
  waiting: 'needs permission',
  finished: 'finished',
  failed: 'failed',
};

export const SubagentCard = memo(function SubagentCard({ data }: NodeProps<SubagentFlowNode>) {
  const { sub } = data;
  return (
    <div
      className={`ad-sub ad-sub--${sub.state}`}
      title={`Subagent of its parent agent: ${sub.title}${sub.description ? ` (${sub.description})` : ''}. Click to open.`}
      data-testid="subagent-card"
    >
      <Anchor />
      <Handle type="source" position={Position.Bottom} isConnectable={false} className="ad-sub__anchor" />
      <Bot size={13} aria-hidden className="ad-sub__icon" />
      <span className="ad-sub__title">{sub.title}</span>
      <span className={`ad-sub__state ad-sub__state--${sub.state}`}>{STATE_LABEL[sub.state]}</span>
    </div>
  );
});

export const SubagentChip = memo(function SubagentChip({ data }: NodeProps<SubagentChipNode>) {
  return (
    <button type="button" className="ad-sub-chip" data-testid="subagent-chip" title="Finished subagents of this agent">
      <Anchor />
      {data.open ? <ChevronUp size={12} aria-hidden /> : <ChevronDown size={12} aria-hidden />}
      {data.open ? 'hide finished' : `${data.finished} finished subagent${data.finished === 1 ? '' : 's'}`}
    </button>
  );
});

export const subagentNodeTypes = { subagent: SubagentCard, 'subagent-chip': SubagentChip };

/** Depth of a subagent below its agent (1 = spawned by the agent itself). */
function depthOf(s: Subagent, byId: Record<string, Subagent>): number {
  let depth = 1;
  let p = s.parent_subagent;
  while (p && byId[p] && depth < 6) {
    depth += 1;
    p = byId[p].parent_subagent;
  }
  return depth;
}

/** Nodes and link edges for the subagents of the agents on the canvas. */
export function subagentScene(
  layout: HierarchyLayout,
  nodes: Record<string, GraphNode>,
  byId: Record<string, Subagent>,
  showFinished: Record<string, boolean>,
): { nodes: (SubagentFlowNode | SubagentChipNode)[]; edges: FlowEdge[] } {
  const outNodes: (SubagentFlowNode | SubagentChipNode)[] = [];
  const outEdges: FlowEdge[] = [];
  for (const id of layout.order) {
    if (nodes[id]?.kind !== 'agent' || layout.frames[id]) continue;
    const subs = subagentsOf(byId, id);
    if (!subs.length) continue;
    const rect = layout.rects[id];
    const scope = layout.parentOf[id];
    const origin = scope ? layout.rects[scope] : { x: 0, y: 0 };
    const finished = subs.filter((s) => !isLive(s));
    const open = !!showFinished[id];
    const shown = [...subs.filter(isLive), ...(open ? finished.slice(-SHOW_FINISHED) : [])];
    let y = rect.y + rect.height + SUB.top;
    for (const s of shown) {
      const depth = depthOf(s, byId);
      outNodes.push({
        id: `sub:${s.id}`,
        type: 'subagent',
        parentId: scope ?? undefined,
        position: { x: rect.x - origin.x + SUB.indent * depth, y: y - origin.y },
        width: SUB.width,
        height: SUB.height,
        draggable: false,
        connectable: false,
        selectable: false,
        deletable: false,
        zIndex: Z.card,
        data: { sub: s, depth },
      });
      const from = s.parent_subagent && shown.some((o) => o.id === s.parent_subagent) ? `sub:${s.parent_subagent}` : id;
      outEdges.push(link(from, `sub:${s.id}`));
      y += SUB.height + SUB.gap;
    }
    if (finished.length) {
      const chip = `subchip:${id}`;
      outNodes.push({
        id: chip,
        type: 'subagent-chip',
        parentId: scope ?? undefined,
        position: { x: rect.x - origin.x + SUB.indent, y: y - origin.y },
        draggable: false,
        connectable: false,
        selectable: false,
        deletable: false,
        zIndex: Z.card,
        data: { parent: id, finished: finished.length, open },
      });
      outEdges.push(link(id, chip));
    }
  }
  return { nodes: outNodes, edges: outEdges };
}

function link(source: string, target: string): FlowEdge {
  return {
    id: `sublink:${target}`,
    source,
    target,
    type: 'smoothstep',
    className: 'ad-sub-link',
    selectable: false,
    deletable: false,
    focusable: false,
    zIndex: Z.edge,
  };
}
