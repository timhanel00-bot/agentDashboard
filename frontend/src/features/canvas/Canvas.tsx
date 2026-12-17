/**
 * The dashboard canvas (WP-A, WP-A2): the whole hierarchy on one canvas. A closed group is a
 * card; clicking it expands it in place into a frame around its members, with the channels that
 * reach it as ports on the border (PLAN 11.8). All graph changes go through the graph endpoints;
 * the store updates from the resulting WebSocket events.
 */
import {
  Background,
  BackgroundVariant,
  ConnectionMode,
  Controls,
  MiniMap,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  SelectionMode,
  useNodesInitialized,
  useNodesState,
  useReactFlow,
  type Connection,
  type NodeChangeset,
  type OnNodeDrag,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { ChevronRight, Copy, Home, LayoutGrid, MousePointerClick, Scissors, Trash2, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import type { Edge, GraphNode } from '../../api/types';
import { views } from '../../app/registry';
import { useDashboard } from '../../app/store';
import { ConfirmHost, ErrorText } from '../../ui';
import { countsByAgent, useAttention } from '../attention/store';
import { BLANK_MIME, PRESET_MIME, presetLooks, usePresets } from '../palette/presets';
import { overPresetPalette, usePresetFromNode } from '../presets/fromNode';
import {
  applyConnection,
  applyPaletteDrop,
  deleteEdge,
  deleteNodeConfirmed,
  deleteNodesConfirmed,
  mergePortsConfirmed,
  moveNode,
  savePosition,
  stackNode,
} from './actions';
import { isShareDrag, openShareDrop, scopeTarget } from '../sharing/drop';
import { useCanvas } from './canvasStore';
import { besideOriginals, clearCut, copyNodes, cutNodes, cutSet, pasteClip, useClipboard } from './clipboard';
import { edgeTypes } from './edges';
import { heatColour, heatWidth, hottest, ramp } from './heat';
import { toStored, type Size } from './layout';
import {
  breadcrumbs,
  buildEdges,
  buildScene,
  channelActivity,
  nextFade,
  visibleEdges,
  decideNodeDrop,
  decidePaletteDrop,
  dropAt,
  dropModeOf,
  focusScope,
  mergeDragging,
  planConnection,
  planPortMerge,
  type CanvasNode,
  type PortFlowNode,
  type XY,
} from './model';
import { nodeTypes } from './nodes';
import { selectionIds } from './selection';
import { subagentNodeTypes, subagentScene, type SubagentCardData, type SubagentChipData } from './subagents';
import { useSubagents } from '../subagents/store';
import { useMessages } from '../messages/store';

const allNodeTypes = { ...nodeTypes, ...subagentNodeTypes };
import './canvas.css';

// Room for the breadcrumbs above and the minimap in the bottom-right corner.
const PADDING = { top: '72px', left: '48px', right: '64px', bottom: '140px' } as const;
const FIT = { padding: PADDING, maxZoom: 1.1, duration: 250 };

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return Boolean(el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)));
}

/** Text is selected somewhere on the page: Ctrl+C/X/V then belong to the browser. */
function hasTextSelection(): boolean {
  const sel = typeof window !== 'undefined' ? window.getSelection?.() : null;
  return Boolean(sel && !sel.isCollapsed && sel.toString().trim());
}

function clientPoint(e: MouseEvent | TouchEvent | React.MouseEvent): XY {
  if ('touches' in e) {
    const t = e.touches[0] ?? e.changedTouches[0];
    return { x: t?.clientX ?? 0, y: t?.clientY ?? 0 };
  }
  return { x: e.clientX, y: e.clientY };
}

function Breadcrumbs() {
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const scope = useCanvas((s) => s.scope);
  const zoomTo = useCanvas((s) => s.zoomTo);
  const select = useDashboard((s) => s.select);
  const path = breadcrumbs(nodes, scope);
  return (
    <nav className="ad-crumbs" aria-label="Group path">
      <button
        type="button"
        className="ad-crumbs__item"
        aria-current={scope === null || undefined}
        title="Show the whole network"
        onClick={() => {
          zoomTo(null);
          select(null);
        }}
      >
        <Home size={13} /> Network
      </button>
      {path.map((g) => (
        <span key={g.id} className="ad-crumbs__step">
          <ChevronRight size={13} className="ad-crumbs__sep" />
          <button
            type="button"
            className="ad-crumbs__item"
            aria-current={g.id === scope || undefined}
            title={`Zoom to ${g.name}`}
            onClick={() => {
              zoomTo(g.id);
              select(g.id);
            }}
          >
            {g.name}
          </button>
        </span>
      ))}
    </nav>
  );
}

function clearSelection() {
  useCanvas.getState().setPicked([]);
  useDashboard.getState().select(null);
}

/** Shown while several nodes are selected, so the keys are not the only way. */
function SelectionBar({ run }: { run: (p: Promise<unknown>) => void }) {
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const selectedId = useDashboard((s) => s.selectedId);
  const picked = useCanvas((s) => s.picked);
  const ids = selectionIds(picked, selectedId, nodes);
  const [done, setDone] = useState<string | null>(null);
  const key = ids.join(',');
  useEffect(() => setDone(null), [key]);
  if (ids.length < 2) return null;
  return (
    <div className="ad-selection-bar" role="toolbar" aria-label="Selection">
      <span className="ad-selection-bar__count">{done ?? `${ids.length} selected`}</span>
      <button
        type="button"
        className="ad-canvas__tool"
        title="Copy (Ctrl+C); Ctrl+V pastes at the pointer"
        onClick={() => {
          copyNodes(ids);
          setDone(`${ids.length} copied · Ctrl+V pastes`);
        }}
      >
        <Copy size={13} /> Copy
      </button>
      <button
        type="button"
        className="ad-canvas__tool"
        title="Cut (Ctrl+X); Ctrl+V moves them to the pointer, Escape cancels"
        onClick={() => {
          cutNodes(ids);
          setDone(`${ids.length} cut · Ctrl+V moves`);
        }}
      >
        <Scissors size={13} /> Cut
      </button>
      <button
        type="button"
        className="ad-canvas__tool ad-canvas__tool--danger"
        title="Delete (Delete key)"
        onClick={() => run(deleteNodesConfirmed(ids).then((ok) => ok && clearSelection()))}
      >
        <Trash2 size={13} /> Delete
      </button>
    </div>
  );
}

function FlowCanvas() {
  const rf = useReactFlow<CanvasNode>();
  const nodes = useDashboard((s) => s.nodes) as Record<string, GraphNode>;
  const edges = useDashboard((s) => s.edges);
  const channels = useDashboard((s) => s.channels);
  const selectedId = useDashboard((s) => s.selectedId);
  const select = useDashboard((s) => s.select);
  const theme = useDashboard((s) => s.theme);
  const expanded = useCanvas((s) => s.expanded);
  const zoom = useCanvas((s) => s.zoom);
  const dropTarget = useCanvas((s) => s.dropTarget);
  const leaving = useCanvas((s) => s.leaving);
  const selectedEdge = useCanvas((s) => s.selectedEdge);
  const expand = useCanvas((s) => s.expand);
  const setDrop = useCanvas((s) => s.setDrop);
  const setScope = useCanvas((s) => s.setScope);
  const selectEdge = useCanvas((s) => s.selectEdge);
  const picked = useCanvas((s) => s.picked);
  const setPicked = useCanvas((s) => s.setPicked);
  const pickedSet = useMemo(() => new Set(picked), [picked]);
  const presets = usePresets((s) => s.presets);
  const attentionItems = useAttention((s) => s.items);
  const [error, setError] = useState<unknown>(null);
  // Card sizes React Flow measured (fold-outs, long errors): frames grow around them.
  const [sizes, setSizes] = useState<Record<string, Size>>({});

  // The focused group follows the selection.
  useEffect(() => setScope(focusScope(nodes, expanded, selectedId)), [nodes, expanded, selectedId, setScope]);

  // Dynamic channels show for a while after a message, then fade (static ones always show).
  const messagesById = useMessages((s) => s.byId);
  const activity = useMemo(() => channelActivity(Object.values(messagesById)), [messagesById]);
  const [now, setNow] = useState(() => Date.now());
  const allGraphEdges = useMemo(() => Object.values(edges) as Edge[], [edges]);
  useEffect(() => setNow(Date.now()), [activity]);
  useEffect(() => {
    const wait = nextFade(allGraphEdges, channels, activity, now);
    if (wait === null) return;
    const timer = setTimeout(() => setNow(Date.now()), wait + 50);
    return () => clearTimeout(timer);
  }, [allGraphEdges, channels, activity, now]);
  const edgeList = useMemo(
    () => visibleEdges(allGraphEdges, channels, activity, now, selectedEdge, selectedId),
    [allGraphEdges, channels, activity, now, selectedEdge, selectedId],
  );
  const looks = useMemo(() => presetLooks(presets), [presets]);
  const attention = useMemo(() => countsByAgent(attentionItems), [attentionItems]);
  const scene = useMemo(
    () =>
      buildScene({
        nodes,
        edges: edgeList,
        allEdges: allGraphEdges,
        channels,
        expanded,
        selectedId,
        picked: pickedSet,
        presets: looks,
        attention,
        dropTarget,
        leaving,
        sizes,
      }),
    [nodes, edgeList, allGraphEdges, channels, expanded, selectedId, pickedSet, looks, attention, dropTarget, leaving, sizes],
  );
  const layout = scene.layout;
  const flowEdges = useMemo(
    () => buildEdges(edgeList, channels, nodes, layout, selectedEdge),
    [edgeList, channels, nodes, layout, selectedEdge],
  );
  // Subagents (WP-H) hang below their parents; they are not graph nodes.
  const subagents = useSubagents((s) => s.byId);
  const showFinished = useSubagents((s) => s.showFinished);
  const subScene = useMemo(
    () => subagentScene(layout, nodes, subagents, showFinished),
    [layout, nodes, subagents, showFinished],
  );
  // Every message may change the scale, and with it the colour of every drawn edge.
  const traffic = useDashboard((s) => s.traffic);
  const maxMessages = useMemo(() => hottest(allGraphEdges, channels, traffic), [allGraphEdges, channels, traffic]);
  const heatedEdges = useMemo(
    () =>
      flowEdges.map((e) => {
        if (!e.data || e.data.channel?.kind === 'dynamic') return e;
        const messages = traffic[e.id] ?? 0;
        return { ...e, data: { ...e.data, messages, heat: heatColour(messages, maxMessages, theme), width: heatWidth(messages, maxMessages) } };
      }),
    [flowEdges, traffic, maxMessages, theme],
  );
  const allEdges = useMemo(() => [...heatedEdges, ...subScene.edges], [heatedEdges, subScene.edges]);
  // Cut nodes (PLAN 11.12) stay where they are, dimmed, until pasted.
  const clip = useClipboard((s) => s.clip);
  const projectId = useDashboard((s) => s.projectId);
  const cut = useMemo(() => cutSet(clip, nodes, projectId), [clip, nodes, projectId]);
  const sceneNodes = useMemo(
    () => [
      ...(cut.size
        ? scene.nodes.map((n) => (cut.has(n.id) ? ({ ...n, className: 'ad-cut' } as CanvasNode) : n))
        : scene.nodes),
      ...(subScene.nodes as unknown as CanvasNode[]),
    ],
    [scene.nodes, subScene.nodes, cut],
  );
  const [flowNodes, setFlowNodes, onNodesChangeBase] = useNodesState<CanvasNode>(sceneNodes);
  // The scene also changes during a drag (drop highlight): keep the dragged nodes where they are.
  useEffect(() => setFlowNodes((prev) => mergeDragging(prev, sceneNodes)), [sceneNodes, setFlowNodes]);

  // A box (Shift+drag) selects cards; an open frame only by a click on its title bar.
  const boxing = useRef(false);

  const onNodesChange = useCallback(
    (changes: NodeChangeset<CanvasNode>) => {
      if (boxing.current) {
        const frames = [...changes].filter((c) => c.type === 'select' && c.selected && rf.getNode(c.id)?.type === 'frame');
        for (const c of frames) changes.remove(c);
      }
      onNodesChangeBase(changes);
      // React Flow selects on a click, a Shift+click, a box or a click on the pane: the picked
      // nodes follow, starting from what is shown selected (the inspector's node included).
      if ([...changes].some((c) => c.type === 'select')) {
        const { nodes: graph, selectedId: inspected } = useDashboard.getState();
        const next = new Set(selectionIds(useCanvas.getState().picked, inspected, graph as Record<string, GraphNode>));
        for (const c of changes) {
          if (c.type !== 'select' || !graph[c.id]) continue;
          if (c.selected) next.add(c.id);
          else next.delete(c.id);
        }
        useCanvas.getState().setPicked([...next]);
      }
      const measured: Record<string, Size> = {};
      for (const c of changes) {
        if (c.type !== 'dimensions' || !c.dimensions) continue;
        const type = rf.getNode(c.id)?.type;
        if (type === 'agent' || type === 'group')
          measured[c.id] = {
            width: Math.round(c.dimensions.width),
            height: Math.round(c.dimensions.height),
          };
      }
      if (!Object.keys(measured).length) return;
      setSizes((prev) => {
        const changed = Object.entries(measured).filter(
          ([id, s]) => !prev[id] || Math.abs(prev[id].width - s.width) > 1 || Math.abs(prev[id].height - s.height) > 1,
        );
        return changed.length ? { ...prev, ...Object.fromEntries(changed) } : prev;
      });
    },
    [onNodesChangeBase, rf],
  );

  // Another node shown in the inspector (a link, a new agent) ends a selection it is not part of.
  useEffect(() => {
    const current = useCanvas.getState().picked;
    if (selectedId && current.length && !current.includes(selectedId)) setPicked([]);
  }, [selectedId, setPicked]);
  useEffect(() => () => useCanvas.getState().setPicked([]), []);

  // Fit the whole network once the first nodes are measured; afterwards move the view only on
  // request (expanding a group zooms to its frame, the breadcrumbs and Fit button ask too).
  const fitted = useRef(false);
  const measured = useNodesInitialized();
  const hasNodes = scene.nodes.length > 0;
  useEffect(() => {
    if (fitted.current || !hasNodes || !measured) return;
    const frame = requestAnimationFrame(() => {
      fitted.current = true;
      void rf.fitView(FIT);
    });
    return () => cancelAnimationFrame(frame);
  }, [hasNodes, measured, rf]);

  const handledZoom = useRef(0);
  useEffect(() => {
    if (!zoom || zoom.seq === handledZoom.current) return;
    const frameNode = zoom.id ? flowNodes.find((n) => n.id === zoom.id && n.type === 'frame') : null;
    if (zoom.id && !frameNode?.measured) return; // not laid out and measured yet
    const frame = requestAnimationFrame(() => {
      handledZoom.current = zoom.seq;
      fitted.current = true;
      void rf.fitView(zoom.id ? { ...FIT, nodes: [{ id: zoom.id }] } : FIT);
    });
    return () => cancelAnimationFrame(frame);
  }, [zoom, flowNodes, rf]);

  const run = useCallback((p: Promise<unknown>) => {
    setError(null);
    p.catch((err: unknown) => setError(err));
  }, []);

  // ------------------------------------------------------------ node drag: stacking and moves

  const dragFrom = useRef<Record<string, XY>>({});

  const onNodeDragStart: OnNodeDrag<CanvasNode> = useCallback(
    (_, __, dragged) => {
      dragFrom.current = {};
      for (const n of dragged) {
        const r = layout.rects[n.id];
        if (r) dragFrom.current[n.id] = { x: r.x, y: r.y };
      }
    },
    [layout],
  );

  const pointerAt = useCallback((e: MouseEvent | TouchEvent) => rf.screenToFlowPosition(clientPoint(e)), [rf]);

  const onNodeDrag: OnNodeDrag<CanvasNode> = useCallback(
    (e, node, dragged) => {
      const graphNode = nodes[node.id];
      if (dragged.length > 1 || !graphNode) return;
      // An agent over the preset palette becomes a preset when dropped (PLAN.md 11.19).
      const overPalette = graphNode.kind === 'agent' && overPresetPalette(e);
      usePresetFromNode.getState().setHover(overPalette);
      if (overPalette) return setDrop(null);
      const point = pointerAt(e);
      const at = dropAt(layout, nodes, point, node.id);
      const parent = graphNode.parent ?? null;
      const out = parent !== null && at.type === 'scope' && at.scope !== parent;
      setDrop(dropModeOf(at, parent), out ? parent : null);
    },
    [nodes, layout, pointerAt, setDrop],
  );

  const onNodeDragStop: OnNodeDrag<CanvasNode> = useCallback(
    (e, node, dragged) => {
      setDrop(null);
      if (dragged.length === 1 && nodes[node.id]?.kind === 'agent' && overPresetPalette(e)) {
        // Back to where it was (the store did not change), and the preset dialog opens.
        useDashboard.setState({ nodes: { ...nodes } });
        usePresetFromNode.getState().open(node.id);
        return;
      }
      usePresetFromNode.getState().setHover(false);
      const absolute = (id: string): XY | null => {
        const internal = rf.getInternalNode(id);
        return internal ? internal.internals.positionAbsolute : null;
      };
      if (dragged.length > 1) {
        for (const n of dragged) {
          const g = nodes[n.id];
          const to = absolute(n.id);
          if (g && to) run(savePosition(n.id, toStored(layout, g.parent ?? null, to)));
        }
        return;
      }
      const graphNode = nodes[node.id];
      const from = dragFrom.current[node.id];
      const to = absolute(node.id);
      if (!graphNode || !from || !to) return;
      const at = dropAt(layout, nodes, pointerAt(e), node.id);
      const action = decideNodeDrop({ dragged: graphNode, at, to, layout });
      if (action.type === 'stack') run(stackNode(node.id, action.target));
      else if (action.type === 'move') run(moveNode(node.id, action.parent, action.position));
      else if (Math.abs(to.x - from.x) > 0.5 || Math.abs(to.y - from.y) > 0.5) run(savePosition(node.id, action.position));
    },
    [nodes, layout, pointerAt, rf, run, setDrop],
  );

  // ------------------------------------------------------------ palette and file drops

  const paletteData = (e: DragEvent): { preset: string | null } | null => {
    const types = e.dataTransfer.types;
    if (types.includes(PRESET_MIME)) return { preset: e.dataTransfer.getData(PRESET_MIME) };
    if (types.includes(BLANK_MIME)) return { preset: null };
    return null;
  };
  const isPalette = (e: DragEvent) => e.dataTransfer.types.includes(PRESET_MIME) || e.dataTransfer.types.includes(BLANK_MIME);
  const hasFiles = (e: DragEvent) => e.dataTransfer.types.includes('Files') && Boolean(views.get('embed'));

  const onDragOver = (e: DragEvent) => {
    const point = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
    const at = dropAt(layout, nodes, point);
    if (isPalette(e)) {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      setDrop(dropModeOf(at, null));
    } else if (isShareDrag(e.dataTransfer) && at.type === 'scope') {
      // Shares (PLAN 11.7): an open frame's body is that group, the empty canvas the level in view.
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      setDrop(at.scope ? { id: at.scope, mode: 'into' } : null);
    } else if (hasFiles(e) && at.type === 'scope' && at.scope) {
      // Files over the body of an open frame go to that group (cards take their own drops).
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      setDrop({ id: at.scope, mode: 'into' });
    }
  };

  const onDrop = (e: DragEvent) => {
    setDrop(null);
    const point = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
    const at = dropAt(layout, nodes, point);
    const data = paletteData(e);
    if (!data) {
      if (at.type === 'scope' && isShareDrag(e.dataTransfer)) {
        if (openShareDrop(e.dataTransfer, scopeTarget(at.scope, useCanvas.getState().scope))) e.preventDefault();
        return;
      }
      if (hasFiles(e) && at.type === 'scope' && at.scope) {
        e.preventDefault();
        const files = Array.from(e.dataTransfer.files);
        const entries = Array.from(e.dataTransfer.items ?? [])
          .map((i) => i.webkitGetAsEntry?.())
          .filter(Boolean);
        if (files.length) {
          useDashboard.getState().openView('embed', {
            node: at.scope,
            files: files as unknown as string,
            entries: entries as unknown as string,
          });
        }
      }
      return;
    }
    e.preventDefault();
    if (data.preset === '') return;
    // Centre the new card under the pointer.
    const topLeft = { x: point.x - 112, y: point.y - 46 };
    run(applyPaletteDrop(data.preset, decidePaletteDrop(at, topLeft, layout, nodes)));
  };

  // ------------------------------------------------------------ edges

  const onConnect = useCallback(
    (c: Connection) => {
      const merge = planPortMerge(c.source, c.target);
      if (merge) {
        run(mergePortsConfirmed(merge, useDashboard.getState().channels));
        return;
      }
      const plan = planConnection(useDashboard.getState().nodes as Record<string, GraphNode>, c.source, c.target);
      if (plan) run(applyConnection(plan));
    },
    [run],
  );

  // ------------------------------------------------------------ keyboard

  // The pointer over the canvas (client coordinates; null when outside): Ctrl+V pastes there.
  const pointer = useRef<XY | null>(null);
  const layoutRef = useRef(layout);
  useEffect(() => {
    layoutRef.current = layout;
  }, [layout]);

  useEffect(() => {
    /** Copy, cut and paste of the selected agents and groups (PLAN 11.12). */
    const onClipboardKey = (key: string, all: Record<string, GraphNode>, selectedId: string | null) => {
      if (key === 'v') {
        const clip = useClipboard.getState().clip;
        if (!clip) return false;
        let target = besideOriginals(clip);
        if (pointer.current) {
          const point = rf.screenToFlowPosition(pointer.current);
          const at = dropAt(layoutRef.current, all, point);
          const parent = at.type === 'scope' ? at.scope : (all[at.id]?.parent ?? null);
          // The pasted nodes' top-left a little above-left of the pointer, as a palette drop.
          target = { parent, position: toStored(layoutRef.current, parent, { x: point.x - 112, y: point.y - 46 }) };
        }
        run(pasteClip(target));
        return true;
      }
      const ids = selectionIds(useCanvas.getState().picked, selectedId, all);
      if (!ids.length) return false;
      if (key === 'c') copyNodes(ids);
      else cutNodes(ids);
      return true;
    };

    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || isTyping(e.target) || document.querySelector('.ad-overlay')) return;
      const canvas = useCanvas.getState();
      if (canvas.renamingEdge) return;
      const state = useDashboard.getState();
      if (state.area) return; // an area (Tasks, Compute) covers the canvas
      const all = state.nodes as Record<string, GraphNode>;
      const key = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && (key === 'c' || key === 'x' || key === 'v')) {
        // Text selected anywhere: ordinary copy and paste of text.
        if (hasTextSelection()) return;
        if (onClipboardKey(key, all, state.selectedId)) e.preventDefault();
        return;
      }
      if (e.key === 'Delete' || e.key === 'Backspace') {
        if (canvas.selectedEdge) {
          e.preventDefault();
          const id = canvas.selectedEdge;
          run(deleteEdge(id).then(() => canvas.selectEdge(null)));
        } else if (!state.view) {
          const ids = selectionIds(canvas.picked, state.selectedId, all);
          if (ids.length > 1) {
            e.preventDefault();
            run(deleteNodesConfirmed(ids).then((ok) => ok && clearSelection()));
          } else if (state.selectedId && all[state.selectedId]) {
            e.preventDefault();
            run(deleteNodeConfirmed(all[state.selectedId]));
          }
        }
      } else if (e.key === 'Escape') {
        if (state.view) return; // the open drawer closes itself
        if (useClipboard.getState().clip?.mode === 'cut') {
          clearCut();
          return;
        }
        if (canvas.selectedEdge) {
          canvas.selectEdge(null);
          return;
        }
        if (selectionIds(canvas.picked, state.selectedId, all).length > 1) {
          clearSelection();
          return;
        }
        canvas.setPicked([]);
        // Collapse the innermost open group holding the selection.
        const holder = focusScope(all, canvas.expanded, state.selectedId);
        if (holder) {
          canvas.collapse(holder);
          state.select(holder);
        } else if (state.selectedId) state.select(null);
      } else if (e.key === 'Enter' && state.selectedId) {
        const g = all[state.selectedId];
        if (g?.kind === 'group' && !canvas.expanded.has(g.id)) canvas.expand(g.id);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [run, rf]);

  const empty = !Object.keys(nodes).length;

  return (
    <div
      className="ad-canvas"
      onDragOver={onDragOver}
      onDrop={onDrop}
      onMouseMove={(e) => {
        pointer.current = { x: e.clientX, y: e.clientY };
      }}
      onMouseLeave={() => {
        pointer.current = null;
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrop(null);
      }}
    >
      <ReactFlow<CanvasNode>
        nodes={flowNodes}
        edges={allEdges}
        nodeTypes={allNodeTypes}
        edgeTypes={edgeTypes}
        forceColorMode={theme}
        connectionMode={ConnectionMode.Loose}
        connectionRadius={36}
        zIndexMode="manual"
        deleteKeyCode={null}
        multiSelectionKeyCode="Shift"
        selectionMode={SelectionMode.Partial}
        onSelectionStart={() => {
          // A new box replaces the selection, also the inspector's node.
          boxing.current = true;
          select(null);
        }}
        onSelectionEnd={() => {
          boxing.current = false;
        }}
        minZoom={0.08}
        maxZoom={2}
        proOptions={{ hideAttribution: true }}
        fitViewOptions={FIT}
        onNodesChange={onNodesChange}
        onNodeClick={(e, n) => {
          selectEdge(null);
          if (e.shiftKey && (n.type === 'agent' || n.type === 'group' || n.type === 'frame')) {
            // Shift+click: React Flow has added the card to the selection or taken it out (the
            // multi-selection key); the inspector follows, and a group card does not expand.
            const now = useCanvas.getState().picked;
            select(now.includes(n.id) ? n.id : (now.at(-1) ?? null));
            return;
          }
          if ((n.type as string) === 'port') {
            // A port is the edge that brings its channel to the group: select that edge, so its
            // whole channel shows and it can be renamed or deleted (Delete key, edge toolbar).
            const { port } = n.data as unknown as PortFlowNode['data'];
            const group = nodes[port.group];
            const outer = allGraphEdges.find(
              (e) =>
                e.channel === port.channel &&
                (e.scope ?? null) === (group?.parent ?? null) &&
                [e.a, e.b].some((ep) => 'node' in ep && ep.node === port.group),
            );
            if (outer) selectEdge(outer.id);
          } else if (n.type === 'group') {
            expand(n.id);
            select(n.id);
          } else if (n.type === 'agent' || n.type === 'frame') select(n.id);
          else if ((n.type as string) === 'subagent')
            useDashboard.getState().openView('subagent', { id: (n.data as unknown as SubagentCardData).sub.id });
          else if ((n.type as string) === 'subagent-chip')
            useSubagents.getState().toggleFinished((n.data as unknown as SubagentChipData).parent);
        }}
        onEdgeClick={(_, edge) => selectEdge(edge.id)}
        onPaneClick={(e) => {
          selectEdge(null);
          setPicked([]);
          // A click on the body of an open frame selects its group.
          const at = dropAt(layout, nodes, rf.screenToFlowPosition(clientPoint(e)));
          select(at.type === 'scope' ? at.scope : null);
        }}
        onNodeDragStart={onNodeDragStart}
        onNodeDrag={onNodeDrag}
        onNodeDragStop={onNodeDragStop}
        onConnect={onConnect}
        isValidConnection={(c) =>
          planPortMerge(c.source, c.target) !== null || planConnection(nodes, c.source, c.target) !== null
        }
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1.3} color="var(--graph-grid)" />
        <Controls showInteractive={false} showFitView={false} position="bottom-left" />
        <MiniMap
          position="bottom-right"
          pannable
          zoomable
          className="ad-minimap"
          style={{ width: 168, height: 112 }}
          nodeColor={(n) =>
            n.type === 'agent'
              ? `var(--state-${(n.data as { node: { state: string } }).node.state})`
              : n.type === 'group'
                ? 'var(--graph-group-border)'
                : n.type === 'frame'
                  ? 'var(--graph-group-bg)'
                  : 'transparent'
          }
          nodeStrokeColor={(n) => (n.type === 'frame' ? 'var(--graph-group-border)' : 'transparent')}
          nodeStrokeWidth={4}
        />
        <Panel position="top-left">
          <Breadcrumbs />
        </Panel>
        <Panel position="top-center">
          <SelectionBar run={run} />
        </Panel>
        <Panel position="top-right" className="ad-canvas__tools">
          {allGraphEdges.length > 0 && (
            <div
              className="ad-heat"
              title="Messages sent over each edge: the stronger and thicker the line, the more. Thin grey: none yet. Dynamic channels keep their own colour. Click an edge for its number."
            >
              <span className="ad-heat__none" aria-hidden /> 0
              <span className="ad-heat__bar" style={{ background: ramp(theme) }} aria-hidden />
              <span data-testid="heat-range">1–{maxMessages} messages</span>
            </div>
          )}
          <button type="button" className="ad-canvas__tool" onClick={() => void rf.fitView(FIT)} title="Fit view">
            <LayoutGrid size={14} /> Fit
          </button>
        </Panel>
        {error ? (
          <Panel position="bottom-center" className="ad-canvas__error">
            <ErrorText error={error} />
            <button type="button" className="ad-icon-btn" aria-label="Dismiss" onClick={() => setError(null)}>
              <X size={12} />
            </button>
          </Panel>
        ) : null}
      </ReactFlow>
      {empty && (
        <div className="ad-canvas__empty">
          <MousePointerClick size={22} />
          <div>No agents yet.</div>
          <div className="ad-muted">Drag a preset or a blank agent from the palette onto the canvas.</div>
        </div>
      )}
      <ConfirmHost />
    </div>
  );
}

export function Canvas() {
  return (
    <ReactFlowProvider>
      <FlowCanvas />
    </ReactFlowProvider>
  );
}
