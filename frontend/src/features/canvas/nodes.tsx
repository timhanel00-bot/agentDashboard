/** Canvas node renderers: agent and group cards, group-boundary ports and the group frame. */
import { Handle, Position, useConnection, type NodeProps } from '@xyflow/react';
import {
  AlarmClock,
  BellRing,
  ChevronDown,
  ChevronRight,
  Crown,
  Expand,
  Globe,
  Link2,
  LogIn,
  LogOut,
  Plug,
  RadioTower,
  Shrink,
  Users,
} from 'lucide-react';
import { memo, useState, type DragEvent, type ReactNode } from 'react';
import type { GraphNode } from '../../api/types';
import { foldoutsFor, nodeFoldouts, useRegistry, views } from '../../app/registry';
import { useDashboard } from '../../app/store';
import { isShareDrag, nodeTarget, openShareDrop } from '../sharing/drop';
import { EditableName } from '../../app/EditableName';
import { VaultRecovery } from '../../app/vault';
import { modelText } from '../models/catalogue';
import { renameNode } from './actions';
import { useCanvas } from './canvasStore';
import { elevationOf } from './elevation';
import { presetColour, PresetIcon } from './icons';
import type { AgentFlowNode, FrameFlowNode, GroupFlowNode, PortFlowNode } from './model';

/** A visible connector on the right, plus a whole-card target while a connection is drawn. */
function Connectors() {
  const connecting = useConnection((c) => c.inProgress);
  return (
    <>
      <Handle type="source" position={Position.Right} className="ad-handle" title="Drag to another node to open a channel" />
      {connecting && (
        <Handle type="target" position={Position.Left} id="drop" className="ad-handle--overlay" isConnectableStart={false} />
      )}
    </>
  );
}

/**
 * Drops on a card share with that agent or group (`share` view, PLAN 11.7: bundles, paths,
 * desktop files); without it, desktop files open the `embed` view (WP-E).
 */
function useFileDrop(node: GraphNode) {
  const [over, setOver] = useState(false);
  const hasFiles = (e: DragEvent) =>
    isShareDrag(e.dataTransfer) || (e.dataTransfer.types.includes('Files') && Boolean(views.get('embed')));
  return {
    over,
    handlers: {
      onDragOver: (e: DragEvent) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        e.stopPropagation();
        e.dataTransfer.dropEffect = 'copy';
        setOver(true);
      },
      onDragLeave: () => setOver(false),
      onDrop: (e: DragEvent) => {
        setOver(false);
        if (!hasFiles(e)) return;
        e.preventDefault();
        e.stopPropagation();
        if (isShareDrag(e.dataTransfer)) {
          openShareDrop(e.dataTransfer, nodeTarget(node));
          return;
        }
        const files = Array.from(e.dataTransfer.files);
        if (!files.length) return;
        // Folder contents are readable only through entries taken during the drop (WP-E).
        const entries = Array.from(e.dataTransfer.items ?? [])
          .map((i) => i.webkitGetAsEntry?.())
          .filter(Boolean);
        // ViewParams are strings; the embed view receives the File objects as `files` (PLAN 11.1).
        useDashboard.getState().openView('embed', {
          node: node.id,
          files: files as unknown as string,
          entries: entries as unknown as string,
        });
      },
    },
  };
}

function Foldouts({ node }: { node: GraphNode }) {
  const all = useRegistry(nodeFoldouts);
  const open = useCanvas((s) => s.foldouts[node.id] ?? null);
  const toggle = useCanvas((s) => s.toggleFoldout);
  const items = foldoutsFor(node, all);
  if (!items.length) return null;
  const active = items.find((f) => f.id === open);
  return (
    <div className="ad-node__foldouts">
      <div className="ad-node__foldout-tabs nodrag">
        {items.map((f) => (
          <button
            key={f.id}
            type="button"
            className="ad-node__foldout-toggle"
            aria-expanded={f.id === open}
            onClick={(e) => {
              e.stopPropagation();
              toggle(node.id, f.id);
            }}
          >
            {f.id === open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
            {f.title}
          </button>
        ))}
      </div>
      {active && (
        <div className="ad-node__foldout nodrag nowheel nopan" onClick={(e) => e.stopPropagation()}>
          <active.component node={node} />
        </div>
      )}
    </div>
  );
}

function AttentionMark({ count }: { count: number }) {
  if (!count) return null;
  return (
    <span className="ad-node__attention" title={`${count} open attention item${count === 1 ? '' : 's'}`}>
      <BellRing size={11} />
      {count}
    </span>
  );
}

function DropHint({ mode }: { mode: 'stack' | 'into' | null }) {
  if (!mode) return null;
  return <div className="ad-node__drop-hint">{mode === 'stack' ? 'Release to group' : 'Release to move in'}</div>;
}

function Card({
  className,
  accent,
  selected,
  dropMode,
  over,
  children,
  handlers,
}: {
  className: string;
  accent?: string;
  selected: boolean;
  dropMode: 'stack' | 'into' | null;
  over: boolean;
  children: ReactNode;
  handlers: ReturnType<typeof useFileDrop>['handlers'];
}) {
  return (
    <div
      className={className}
      data-selected={selected || undefined}
      data-drop={dropMode ?? undefined}
      data-files={over || undefined}
      style={accent ? ({ '--node-accent': accent } as React.CSSProperties) : undefined}
      {...handlers}
    >
      {children}
    </div>
  );
}

/** Manager and coordinator markers (PLAN 11.6): different icon, colour and word. */
export function ElevationMark({ node }: { node: GraphNode }) {
  const elevation = elevationOf(node);
  if (elevation === 'manager') {
    return (
      <span
        className="ad-node__role"
        data-role="manager"
        title="Manager: may message, create, edit, start and stop nodes in its scope"
      >
        <Crown size={11} /> manager
      </span>
    );
  }
  if (elevation === 'coordinator') {
    return (
      <span className="ad-node__role" data-role="coordinator" title="Coordinator: may message every node in its scope">
        <RadioTower size={11} /> coordinator
      </span>
    );
  }
  return null;
}

/** Agents of other projects this one has a channel with (PLAN.md 11.3): drawn as a dashed
 * marker on the card, naming who opened the channel and the other end's project. */
export function CrossProjectLinks({ node }: { node: GraphNode }) {
  const edges = useDashboard((s) => s.edges);
  const channels = useDashboard((s) => s.channels);
  const foreign = useDashboard((s) => s.foreign);
  const nodes = useDashboard((s) => s.nodes);
  const links: { key: string; text: string; title: string }[] = [];
  for (const e of Object.values(edges)) {
    const ends = [e.a, e.b].map((ep) => ('node' in ep ? ep.node : null));
    if (!ends.includes(node.id)) continue;
    const other = ends.find((id) => id && id !== node.id && foreign[id]);
    if (!other) continue;
    const f = foreign[other];
    const channel = channels[e.channel];
    const opener = channel?.opened_by ? (nodes[channel.opened_by]?.name ?? foreign[channel.opened_by]?.name ?? '') : '';
    links.push({
      key: e.id,
      text: `${f.project_name} / ${f.name}`,
      title: `Channel ${channel?.name ?? ''} to ${f.name} in project ${f.project_name}${opener ? `, opened by ${opener}` : ''}`,
    });
  }
  if (!links.length) return null;
  return (
    <ul className="ad-node__cross" aria-label="channels to other projects">
      {links.map((l) => (
        <li key={l.key} title={l.title}>
          <Link2 size={11} /> {l.text}
        </li>
      ))}
    </ul>
  );
}

export const AgentCard = memo(function AgentCard({ data, selected }: NodeProps<AgentFlowNode>) {
  const { node, central, look, attention, dropMode } = data;
  const { over, handlers } = useFileDrop(node);
  const accent = presetColour(look?.colour);
  const detail = [look?.name ?? (node.preset || null), node.runtime].filter(Boolean);
  const model = modelText(node);
  return (
    <Card
      className={`ad-node ad-node--agent${central ? ' ad-node--central' : ''}`}
      accent={accent}
      selected={selected}
      dropMode={dropMode}
      over={over}
      handlers={handlers}
    >
      <div className="ad-node__head">
        <span className="ad-node__icon">
          <PresetIcon name={look?.icon} preset={node.preset} logo={look?.logo} size={central ? 20 : 16} />
        </span>
        <div className="ad-node__titles">
          <EditableName className="ad-node__name" name={node.name} onSave={(name) => renameNode(node.id, name)} />
          <div className="ad-node__meta" title={detail.join(' · ')}>
            {central ? 'Orchestrator · hub' : detail.join(' · ')}
          </div>
          <div className="ad-node__meta ad-node__model" title={`Model: ${model}`} data-testid="agent-model">
            {model}
          </div>
        </div>
        <AttentionMark count={attention} />
      </div>
      <div className="ad-node__status">
        <span className="ad-node__state" data-state={node.state}>
          <span className="ad-dot" style={{ background: `var(--state-${node.state})` }} />
          {node.state}
        </span>
        <span className="ad-spacer" />
        <ElevationMark node={node} />
        {node.kind === 'agent' && node.options.cross_project && (
          <span className="ad-node__role" data-role="cross" title="Reaches other projects (messages only)">
            <Globe size={11} /> cross-project
          </span>
        )}
        {node.options.wake_interval_s > 0 && (
          <span className="ad-node__flag" title={`Wakes every ${node.options.wake_interval_s} s`}>
            <AlarmClock size={11} />
          </span>
        )}
      </div>
      <StartProgress node={node} />
      <StartProblem node={node} />
      <CrossProjectLinks node={node} />
      <Foldouts node={node} />
      <DropHint mode={dropMode} />
      <Connectors />
    </Card>
  );
});

const LIVE_STATES = new Set(['starting', 'idle', 'working', 'waiting', 'blocked']);

/** Why the agent's start failed (a locked terok vault, a failed project setup, ...). */
function StartProblem({ node }: { node: GraphNode }) {
  if (node.kind !== 'agent' || LIVE_STATES.has(node.state)) return null;
  if (node.state === 'error' && node.error) {
    return (
      <>
        <div className="ad-node__error" title={node.error} role="alert">
          {node.error}
        </div>
        <VaultRecovery agent={node} />
      </>
    );
  }
  return <VaultRecovery agent={node} />;
}

/** While an agent starts, the runtime's latest progress line (a terok start takes minutes). */
function StartProgress({ node }: { node: GraphNode }) {
  const text = useCanvas((s) => s.progress[node.id]);
  if (node.kind !== 'agent' || node.state !== 'starting' || !text) return null;
  return (
    <div className="ad-node__progress" title={text}>
      {text}
    </div>
  );
}

export const GroupCard = memo(function GroupCard({ data, selected }: NodeProps<GroupFlowNode>) {
  const { node, members, childCount, ports, attention, dropMode } = data;
  const { over, handlers } = useFileDrop(node);
  const shown = members.slice(0, 4);
  return (
    <Card className="ad-node ad-node--group" selected={selected} dropMode={dropMode} over={over} handlers={handlers}>
      <div className="ad-node__head">
        <span className="ad-node__icon ad-node__icon--group">
          <Users size={16} strokeWidth={1.75} />
        </span>
        <div className="ad-node__titles">
          <EditableName
            className="ad-node__name"
            name={node.name}
            onSave={(name) => renameNode(node.id, name)}
            onClick={() => {
              useCanvas.getState().selectEdge(null);
              useCanvas.getState().expand(node.id);
              useDashboard.getState().select(node.id);
            }}
          />
          <div className="ad-node__meta">
            {childCount} member{childCount === 1 ? '' : 's'}
            {ports ? ` · ${ports} port${ports === 1 ? '' : 's'}` : ''}
          </div>
        </div>
        <AttentionMark count={attention} />
      </div>
      <ul className="ad-node__members">
        {shown.map((m) => (
          <li key={m.id} title={`${m.name}: ${m.state}`}>
            <span className="ad-dot" style={{ background: `var(--state-${m.state})` }} />
            <span className="ad-node__member-name">{m.name}</span>
          </li>
        ))}
        {members.length > shown.length && <li className="ad-muted">+{members.length - shown.length} more</li>}
        {!members.length && <li className="ad-muted">empty</li>}
      </ul>
      <div className="ad-node__open-hint">
        <Expand size={11} /> Click to expand
      </div>
      <Foldouts node={node} />
      <DropHint mode={dropMode} />
      <Connectors />
    </Card>
  );
});

export const PortMarker = memo(function PortMarker({ data }: NodeProps<PortFlowNode>) {
  const { port, side } = data;
  const handleSide = {
    left: Position.Left,
    right: Position.Right,
    top: Position.Top,
    bottom: Position.Bottom,
  }[side];
  return (
    <div
      className="ad-port"
      data-side={side}
      data-connected={port.connected || undefined}
      title={
        port.connected
          ? `Channel ${port.channelName} crosses the border of the group here. Click to show the channel and rename or delete its edges.`
          : `Channel ${port.channelName} reaches this group but delivers to nobody: draw an edge from here to a member, or click to select the channel and delete it`
      }
    >
      <Plug size={12} />
      <span className="ad-port__name">{port.channelName}</span>
      {!port.connected && <span className="ad-port__warn">no receiver</span>}
      <Handle
        type="source"
        position={handleSide}
        className="ad-handle ad-handle--port"
        title="Drag to a member to wire this channel, or onto another port of this group to merge both channels into one"
      />
    </div>
  );
});

/** An expanded group: a frame around its members, with a title bar to drag, select and collapse. */
export const GroupFrame = memo(function GroupFrame({ data, selected }: NodeProps<FrameFlowNode>) {
  const { group, childCount, ports, attention, dropMode, leaving } = data;
  const collapse = useCanvas((s) => s.collapse);
  const { over, handlers } = useFileDrop(group);
  return (
    <div
      className="ad-frame"
      data-depth={Math.min(data.depth, 3)}
      data-selected={selected || undefined}
      data-drop={dropMode ?? undefined}
      data-leaving={leaving || undefined}
    >
      <div className="ad-frame__head" data-files={over || undefined} {...handlers}>
        <Users size={13} />
        <EditableName className="ad-frame__name" name={group.name} onSave={(name) => renameNode(group.id, name)} />
        <span className="ad-frame__meta">
          {childCount} member{childCount === 1 ? '' : 's'}
          {ports ? ` · ${ports} port${ports === 1 ? '' : 's'}` : ''}
        </span>
        <AttentionMark count={attention} />
        <button
          type="button"
          className="ad-icon-btn ad-frame__collapse nodrag"
          aria-label={`Collapse ${group.name}`}
          title="Collapse into a card (Esc)"
          onClick={(e) => {
            e.stopPropagation();
            collapse(group.id);
            useDashboard.getState().select(group.id);
          }}
        >
          <Shrink size={13} />
        </button>
      </div>
      {dropMode && (
        <div className="ad-frame__hint ad-frame__hint--into">
          <LogIn size={14} /> Release to move into {group.name}
        </div>
      )}
      {leaving && (
        <div className="ad-frame__hint">
          <LogOut size={14} /> Release to move out of {group.name}
        </div>
      )}
    </div>
  );
});

export const nodeTypes = {
  agent: AgentCard,
  group: GroupCard,
  port: PortMarker,
  frame: GroupFrame,
};
