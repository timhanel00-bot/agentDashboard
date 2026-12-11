/**
 * Copy, cut and paste of agents and groups (PLAN.md 11.12). The clipboard holds node ids, the
 * project they came from and whether they were cut; it is kept in localStorage so a copy
 * survives a project switch and a reload. Pasting is one server call (`POST /api/nodes/paste`):
 * copies arrive whole or not at all, a cut moves the originals.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { confirmedMove } from './actions';
import type { Scope, XY } from './model';

export const CLIPBOARD_KEY = 'agentDashboard.canvas.clipboard';

export interface Clip {
  mode: 'copy' | 'cut';
  /** Project the nodes belong to. */
  project: string | null;
  nodes: string[];
  /** Names at the time of copying, for labels. */
  names: string[];
}

function load(): Clip | null {
  try {
    const raw = JSON.parse(localStorage.getItem(CLIPBOARD_KEY) ?? 'null') as Clip | null;
    return raw && Array.isArray(raw.nodes) && (raw.mode === 'copy' || raw.mode === 'cut') ? raw : null;
  } catch {
    return null;
  }
}

function save(clip: Clip | null) {
  try {
    if (clip) localStorage.setItem(CLIPBOARD_KEY, JSON.stringify(clip));
    else localStorage.removeItem(CLIPBOARD_KEY);
  } catch {
    // Storage disabled: the clipboard lives until the page reloads.
  }
}

interface ClipboardState {
  clip: Clip | null;
  set(clip: Clip | null): void;
}

export const useClipboard = create<ClipboardState>()((set) => ({
  clip: load(),
  set(clip) {
    save(clip);
    set({ clip });
  },
}));

function take(mode: Clip['mode'], ids: string[]) {
  const { nodes, projectId } = useDashboard.getState();
  const found = ids.filter((id) => nodes[id]);
  if (!found.length) return;
  useClipboard.getState().set({
    mode,
    project: projectId,
    nodes: found,
    names: found.map((id) => nodes[id].name),
  });
}

export const copyNodes = (ids: string[]) => take('copy', ids);
export const cutNodes = (ids: string[]) => take('cut', ids);
export const clearCut = () => {
  if (useClipboard.getState().clip?.mode === 'cut') useClipboard.getState().set(null);
};

/** The node ids drawn dimmed: what was cut in the project shown, with everything inside. */
export function cutSet(clip: Clip | null, nodes: Record<string, GraphNode>, project: string | null): Set<string> {
  const out = new Set<string>();
  if (!clip || clip.mode !== 'cut' || (clip.project && project && clip.project !== project)) return out;
  for (const id of clip.nodes) if (nodes[id]) out.add(id);
  let grew = true;
  while (grew) {
    grew = false;
    for (const n of Object.values(nodes)) {
      if (n.parent && out.has(n.parent) && !out.has(n.id)) {
        out.add(n.id);
        grew = true;
      }
    }
  }
  return out;
}

/** A paste target; `position: null` puts copies beside their originals (cut nodes stay put). */
export interface PasteTarget {
  parent: Scope;
  position: XY | null;
}

/** Where a paste without a pointer goes: the level of the originals when it is shown. */
export function besideOriginals(clip: Clip): PasteTarget {
  const nodes = useDashboard.getState().nodes;
  const first = clip.nodes.map((id) => nodes[id]).find(Boolean);
  return { parent: first?.parent ?? null, position: null };
}

/** Paste the clipboard; resolves with the pasted nodes (selecting the first). */
export async function pasteClip(target?: PasteTarget): Promise<GraphNode[]> {
  const clip = useClipboard.getState().clip;
  if (!clip) return [];
  const { projectId, projects } = useDashboard.getState();
  if (clip.mode === 'cut' && clip.project && projectId && clip.project !== projectId) {
    const from = projects.find((p) => p.id === clip.project)?.name ?? 'its own project';
    throw new Error(`Cut nodes can only be pasted in the project they come from (${from}). Copy them to paste here.`);
  }
  const to = target ?? besideOriginals(clip);
  const position = to.position ? { x: Math.round(to.position.x), y: Math.round(to.position.y) } : null;
  const result = await confirmedMove((close_bridges) =>
    unwrap(
      api.POST('/api/nodes/paste', {
        body: { nodes: clip.nodes, mode: clip.mode, project: projectId, parent: to.parent, position, close_bridges },
      }),
    ),
  );
  if (!result) return [];
  if (clip.mode === 'cut') useClipboard.getState().set(null);
  const first = result.nodes[0];
  if (first) useDashboard.getState().select(first.id);
  return result.nodes;
}
