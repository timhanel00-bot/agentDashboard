/**
 * Channel edge: a floating edge between the borders of two cards (so it needs no handle sides),
 * curved apart when several channels join the same pair, labelled with the channel name.
 * Dynamic (super mode) channels are dashed and name their opener. A selected edge shows a small
 * menu (rename, delete) and the channel's options (PLAN.md 11.9); double-clicking the label
 * renames inline. A one-way channel draws an arrowhead at the receiving (`b`) end of every edge,
 * also on edges that end at a port marker and carry no label; a paused channel is drawn faint
 * and dotted.
 */
import { BaseEdge, EdgeLabelRenderer, useInternalNode, useNodesStore, type EdgeProps, type InternalNode } from '@xyflow/react';
import { useShallow } from 'zustand/react/shallow';
import { ArrowRight, Check, FileX, Pause, Pencil, Trash2, X } from 'lucide-react';
import { useRef, useState, type CSSProperties } from 'react';
import { useCanvas } from './canvasStore';
import { deleteEdge, renameChannel } from './actions';
import { ChannelOptionsPanel, describeOptions } from './channelOptions';
import { FRAME_HEAD_WIDTH } from './layout';
import { Z, type ChannelFlowEdge, type XY } from './model';

function rectOf(node: InternalNode) {
  const { x, y } = node.internals.positionAbsolute;
  return {
    x,
    y,
    width: node.measured.width ?? 0,
    height: node.measured.height ?? 0,
  };
}

/** Point where the line from the rect centre towards `to` leaves the rect. */
export function borderPoint(rect: { x: number; y: number; width: number; height: number }, to: XY): XY {
  const cx = rect.x + rect.width / 2;
  const cy = rect.y + rect.height / 2;
  const dx = to.x - cx;
  const dy = to.y - cy;
  if (dx === 0 && dy === 0) return { x: cx, y: cy };
  const sx = rect.width / 2 / Math.abs(dx || 1e-9);
  const sy = rect.height / 2 / Math.abs(dy || 1e-9);
  const s = Math.min(sx, sy);
  return { x: cx + dx * s, y: cy + dy * s };
}

type Box = { x: number; y: number; width: number; height: number };

/** Quadratic curve between two points, bent sideways by `offset` lanes, and further when that
 * keeps it from running behind one of `obstacles` (other cards, ports and frame title bars). The
 * label sits at the middle unless that point lies on an obstacle; then at the point nearest the
 * middle that is clear. */
export function curve(
  a: XY,
  b: XY,
  offset: number,
  obstacles: Box[] = [],
): { path: string; label: XY; angle: number } {
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const control = (bend: number): XY => ({
    x: mx - (dy / len) * bend,
    y: my + (dx / len) * bend,
  });
  const point = (c: XY, t: number): XY => ({
    x: (1 - t) * (1 - t) * a.x + 2 * (1 - t) * t * c.x + t * t * b.x,
    y: (1 - t) * (1 - t) * a.y + 2 * (1 - t) * t * c.y + t * t * b.y,
  });
  // Route around cards: of a few bends, the one whose curve runs behind the fewest cards, and of
  // those the one closest to the plain lane.
  const behind = (c: XY) => {
    let n = 0;
    for (let t = 0.06; t < 0.95; t += 0.04) {
      const p = point(c, t);
      if (obstacles.some((r) => p.x > r.x - 6 && p.x < r.x + r.width + 6 && p.y > r.y - 6 && p.y < r.y + r.height + 6)) n++;
    }
    return n;
  };
  const lane = offset * 56;
  let c = control(lane);
  if (obstacles.length && behind(c) > 0) {
    let best = { c, hits: behind(c), extra: 0 };
    for (const extra of [70, -70, 140, -140, 220, -220, 320, -320, 450, -450]) {
      const cc = control(lane + extra);
      const hits = behind(cc);
      if (hits < best.hits) best = { c: cc, hits, extra };
      if (hits === 0) break;
    }
    c = best.c;
  }
  const at = (t: number): XY => point(c, t);
  // About half a label's width and height.
  const PX = 30;
  const PY = 14;
  const covered = (p: XY) =>
    obstacles.some((r) => p.x > r.x - PX && p.x < r.x + r.width + PX && p.y > r.y - PY && p.y < r.y + r.height + PY);
  let label = at(0.5);
  if (covered(label)) {
    for (const step of [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45]) {
      const free = [at(0.5 - step), at(0.5 + step)].find((p) => !covered(p));
      if (free) {
        label = free;
        break;
      }
    }
  }
  // Direction of the curve where it arrives at `b`, in degrees (for an arrowhead).
  const angle = (Math.atan2(b.y - c.y, b.x - c.x) * 180) / Math.PI;
  return { path: `M ${a.x},${a.y} Q ${c.x},${c.y} ${b.x},${b.y}`, label, angle };
}

function RenameInput({ initial, onDone: done }: { initial: string; onDone: (name: string | null) => void }) {
  const [value, setValue] = useState(initial);
  // Submitting unmounts the input, which blurs it: finish only once.
  const finished = useRef(false);
  const onDone = (name: string | null) => {
    if (finished.current) return;
    finished.current = true;
    done(name);
  };
  return (
    <form
      className="ad-edge-label__rename"
      onSubmit={(e) => {
        e.preventDefault();
        onDone(value.trim() || null);
      }}
    >
      <input
        className="ad-input"
        autoFocus
        value={value}
        aria-label="Channel name"
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          // Keep keys away from React Flow's edge wrapper (Enter/Escape toggle its selection).
          e.stopPropagation();
          if (e.key === 'Escape') onDone(null);
        }}
        onBlur={() => onDone(value.trim() && value.trim() !== initial ? value.trim() : null)}
      />
      <button type="submit" className="ad-icon-btn" aria-label="Save name">
        <Check size={12} />
      </button>
      <button
        type="button"
        className="ad-icon-btn"
        aria-label="Cancel"
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => onDone(null)}
      >
        <X size={12} />
      </button>
    </form>
  );
}

export function ChannelEdge({ id, source, target, data, selected }: EdgeProps<ChannelFlowEdge>) {
  const s = useInternalNode(source);
  const t = useInternalNode(target);
  const renaming = useCanvas((st) => st.renamingEdge === id);
  const setRenaming = useCanvas((st) => st.renameEdge);
  const selectEdge = useCanvas((st) => st.selectEdge);
  const [error, setError] = useState<string | null>(null);
  // Cards, port markers and frame title bars other than the edge's own ends: the label must
  // not land on top of one.
  const obstacles = useNodesStore(
    useShallow((st) =>
      [...st.nodeLookup.values()]
        .filter((n) => n.id !== source && n.id !== target && !n.hidden)
        .map((n) => {
          const { x, y } = n.internals.positionAbsolute;
          const w = n.measured.width ?? 0;
          const h = n.measured.height ?? 0;
          // A frame is an obstacle only where its title bar sits on the top border.
          return n.type === 'frame' ? `${x},${y - 18},${Math.min(w, FRAME_HEAD_WIDTH)},36` : `${x},${y},${w},${h}`;
        }),
    ),
  ).map((key: string) => {
    const [x, y, width, height] = key.split(',').map(Number);
    return { x, y, width, height };
  });
  if (!s || !t) return null;
  const sr = rectOf(s);
  const tr = rectOf(t);
  const sc = { x: sr.x + sr.width / 2, y: sr.y + sr.height / 2 };
  const tc = { x: tr.x + tr.width / 2, y: tr.y + tr.height / 2 };
  const end = borderPoint(tr, sc);
  const { path, label, angle } = curve(borderPoint(sr, tc), end, data?.offset ?? 0, obstacles);
  const channel = data?.channel;
  const dynamic = channel?.kind === 'dynamic';
  const closed = channel && (channel.options?.paused ?? !channel.open);
  const oneWay = channel?.options?.direction === 'one_way';
  const noFiles = channel?.options && !channel.options.files;
  const name = channel?.name ?? '?';
  const heat = data?.heat ? ({ '--edge-heat': data.heat, '--edge-width': `${data.width}px` } as CSSProperties) : undefined;
  const used = data?.messages === undefined ? null : `${data.messages} message${data.messages === 1 ? '' : 's'} sent over this edge`;

  const finishRename = async (value: string | null) => {
    setRenaming(null);
    if (!value || !channel || value === channel.name) return;
    try {
      setError(null);
      await renameChannel(channel.id, value);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        style={heat}
        interactionWidth={18}
        className={`ad-edge${dynamic ? ' ad-edge--dynamic' : ''}${selected ? ' ad-edge--selected' : ''}${closed ? ' ad-edge--closed' : ''}`}
      />
      {oneWay && (
        <path
          className={`ad-edge-arrow${selected ? ' ad-edge-arrow--selected' : ''}${closed ? ' ad-edge-arrow--closed' : ''}`}
          data-testid="edge-arrow"
          style={heat}
          d="M 0,0 L -11,-5.5 L -8,0 L -11,5.5 Z"
          transform={`translate(${end.x},${end.y}) rotate(${angle})`}
        />
      )}
      {/* An edge that ends at a port marker needs no label of its own: the marker names the
          channel. Its label (with the menu) shows while the edge is selected. */}
      {(!data?.viaPort || selected || renaming || error) && (
        <EdgeLabelRenderer>
          <div
            className="ad-edge-label nodrag nopan"
            data-dynamic={dynamic || undefined}
            data-selected={selected || undefined}
            style={{
              transform: `translate(-50%, -50%) translate(${label.x}px, ${label.y}px)`,
              zIndex: selected || renaming ? Z.selected + 1 : Z.label,
            }}
            onClick={(e) => {
              e.stopPropagation();
              // While renaming, clicks come from the form (Enter clicks its submit button), and
              // selecting would end the rename before the submit lands.
              if (!renaming) selectEdge(id);
            }}
            onDoubleClick={(e) => {
              e.stopPropagation();
              setRenaming(id);
            }}
            data-paused={closed || undefined}
            title={`${dynamic ? `Dynamic channel ${name}${data?.openedBy ? `, opened by ${data.openedBy}` : ''}` : `Channel ${name}`}: ${describeOptions(channel?.options)}${used ? `, ${used}` : ''}`}
          >
            {renaming ? (
              <RenameInput initial={name} onDone={finishRename} />
            ) : (
              <>
                <span className="ad-edge-label__name">{name}</span>
                {/* Points along the flow (the direction in which the edge arrives at its b end). */}
                {oneWay && (
                  <ArrowRight
                    size={11}
                    aria-label="one-way"
                    className="ad-edge-label__flag"
                    style={{ transform: `rotate(${Math.round(angle)}deg)` }}
                  />
                )}
                {closed && <Pause size={11} aria-label="paused" className="ad-edge-label__flag" />}
                {noFiles && <FileX size={11} aria-label="no files" className="ad-edge-label__flag" />}
                {dynamic && data?.openedBy && <span className="ad-edge-label__by">by {data.openedBy}</span>}
                {selected && (
                  <span className="ad-edge-label__menu">
                    <button
                      type="button"
                      className="ad-icon-btn"
                      aria-label="Rename channel"
                      title="Rename (double-click)"
                      onClick={(e) => {
                        e.stopPropagation();
                        setRenaming(id);
                      }}
                    >
                      <Pencil size={12} />
                    </button>
                    <button
                      type="button"
                      className="ad-icon-btn ad-icon-btn--danger"
                      aria-label="Delete edge"
                      title="Delete (Del)"
                      onClick={(e) => {
                        e.stopPropagation();
                        void deleteEdge(id)
                          .then(() => selectEdge(null))
                          .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
                      }}
                    >
                      <Trash2 size={12} />
                    </button>
                  </span>
                )}
              </>
            )}
            {selected && !renaming && channel?.options && (
              <ChannelOptionsPanel
                channel={channel}
                from={data?.fromName ?? '?'}
                to={data?.toName ?? '?'}
                used={used}
                onError={setError}
              />
            )}
            {error && <span className="ad-edge-label__error">{error}</span>}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export const edgeTypes = { channel: ChannelEdge };
