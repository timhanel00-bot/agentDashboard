/**
 * Canvas UI state: which groups are expanded (kept in localStorage), the focused group, drag
 * feedback, open fold-outs and the nodes selected together.
 */
import { create } from 'zustand';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { ancestorsOf } from './layout';
import type { DropMode, Scope } from './model';

/** localStorage key: `{ [project]: groupIds[] }`. Group ids are unique across projects. */
export const EXPANDED_KEY = 'agentDashboard.canvas.expanded';

/** The project shown (PLAN 11.3); "default" only before the projects are loaded. */
function projectKey(): string {
  return useDashboard.getState().projectId ?? 'default';
}

function readAll(): Record<string, string[]> {
  try {
    const raw = JSON.parse(localStorage.getItem(EXPANDED_KEY) ?? '{}') as unknown;
    return raw && typeof raw === 'object' ? (raw as Record<string, string[]>) : {};
  } catch {
    return {};
  }
}

export function loadExpanded(): Set<string> {
  const ids = readAll()[projectKey()];
  return new Set(Array.isArray(ids) ? ids.filter((x) => typeof x === 'string') : []);
}

function saveExpanded(expanded: Set<string>) {
  try {
    localStorage.setItem(EXPANDED_KEY, JSON.stringify({ ...readAll(), [projectKey()]: [...expanded] }));
  } catch {
    // Storage full or disabled: expansion just is not remembered.
  }
}

export interface ZoomRequest {
  /** Group whose frame to show, or null for the whole network. */
  id: string | null;
  seq: number;
}

interface CanvasState {
  /** Expanded groups. A group inside a collapsed one stays in the set and reopens with it. */
  expanded: Set<string>;
  /** The innermost open group holding the selection (where clicks in the palette add nodes). */
  scope: Scope;
  /** Pending request to move the view to a frame, handled by the canvas once it is laid out. */
  zoom: ZoomRequest | null;
  dropTarget: { id: string; mode: DropMode } | null;
  /** The open group a member is being dragged out of. */
  leaving: string | null;
  /** Open fold-out per node id. */
  foldouts: Record<string, string | null>;
  selectedEdge: string | null;
  /** Nodes selected together by a box (Shift+drag) or Shift+click (PLAN 11.12); the inspector
   * shows the dashboard's `selectedId`, which may be one of them. */
  picked: string[];
  /** Edge whose channel name is being edited inline. */
  renamingEdge: string | null;
  /** Latest runtime progress line per agent (`runtime.progress`, e.g. a terok start). */
  progress: Record<string, string>;

  expand(id: string, zoom?: boolean): void;
  collapse(id: string): void;
  /** Show a group: expand it and every group around it, focus it and zoom to it (null: the top). */
  enter(scope: Scope, parent?: Scope): void;
  zoomTo(id: string | null): void;
  setScope(scope: Scope): void;
  setDrop(target: { id: string; mode: DropMode } | null, leaving?: string | null): void;
  toggleFoldout(nodeId: string, foldout: string): void;
  selectEdge(id: string | null): void;
  setPicked(ids: string[]): void;
  renameEdge(id: string | null): void;
  setProgress(agent: string, text: string): void;
}

let seq = 0;

export const useCanvas = create<CanvasState>()((set, get) => ({
  expanded: loadExpanded(),
  scope: null,
  zoom: null,
  dropTarget: null,
  leaving: null,
  foldouts: {},
  selectedEdge: null,
  picked: [],
  renamingEdge: null,
  progress: {},

  expand(id, zoom = true) {
    const expanded = new Set(get().expanded);
    expanded.add(id);
    saveExpanded(expanded);
    set({ expanded, zoom: zoom ? { id, seq: ++seq } : get().zoom });
  },
  collapse(id) {
    const expanded = new Set(get().expanded);
    if (!expanded.delete(id)) return;
    saveExpanded(expanded);
    set({ expanded });
  },
  enter(scope) {
    if (!scope) {
      set({ scope: null });
      return;
    }
    const nodes = useDashboard.getState().nodes as Record<string, GraphNode>;
    const expanded = new Set(get().expanded);
    for (const id of [...ancestorsOf(nodes, scope), scope]) expanded.add(id);
    saveExpanded(expanded);
    set({
      expanded,
      scope,
      zoom: { id: scope, seq: ++seq },
      dropTarget: null,
      leaving: null,
    });
  },
  zoomTo(id) {
    set({ zoom: { id, seq: ++seq } });
  },
  setScope(scope) {
    if (get().scope !== scope) set({ scope });
  },
  setDrop(target, leaving = null) {
    set((s) =>
      s.dropTarget?.id === target?.id && s.dropTarget?.mode === target?.mode && s.leaving === leaving
        ? s
        : { dropTarget: target, leaving },
    );
  },
  toggleFoldout(nodeId, foldout) {
    set((s) => ({
      foldouts: {
        ...s.foldouts,
        [nodeId]: s.foldouts[nodeId] === foldout ? null : foldout,
      },
    }));
  },
  selectEdge(id) {
    set({ selectedEdge: id, renamingEdge: null });
  },
  setPicked(ids) {
    const same = ids.length === get().picked.length && ids.every((id, i) => id === get().picked[i]);
    if (!same) set({ picked: ids });
  },
  renameEdge(id) {
    set({ renamingEdge: id });
  },
  setProgress(agent, text) {
    set((s) => ({ progress: { ...s.progress, [agent]: text } }));
  },
}));

// Each project remembers its own expanded groups: reload them when the project changes.
let shownProject = useDashboard.getState().projectId;
useDashboard.subscribe((state) => {
  if (state.projectId === shownProject) return;
  shownProject = state.projectId;
  useCanvas.setState({
    expanded: loadExpanded(),
    scope: null,
    zoom: null,
    dropTarget: null,
    leaving: null,
    foldouts: {},
    selectedEdge: null,
    picked: [],
    renamingEdge: null,
  });
});
