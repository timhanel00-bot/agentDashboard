/**
 * Presets for the palette (PLAN 11.1, WP-D backend). If `GET /api/presets` fails (backend
 * package missing or broken) the store reports `available: false` and the palette offers only
 * the blank agent.
 */
import { useMemo } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { GraphNode, Schemas } from '../../api/types';
import { useDashboard } from '../../app/store';
import type { PresetLook } from '../canvas/model';
import { decidedByUser, draftFromPreset } from '../inspector/settings';

export type Preset = Schemas['Preset'];
export type InstantiateRequest = Schemas['InstantiateRequest'];

export const PRESET_MIME = 'application/x-agentdashboard-preset';
/** Palette entry for an agent without preset; dropping it opens the create dialog. */
export const BLANK_MIME = 'application/x-agentdashboard-blank';
/** The blank agent in the order of the palette; every other entry is a preset id. */
export const BLANK = ':blank';

interface PresetState {
  project: string | null;
  presets: Preset[];
  /** The palette from top to bottom: preset ids and `BLANK`. */
  order: string[];
  available: boolean;
  loaded: boolean;
  load(): Promise<void>;
  /** Put an entry before another one (null: last). */
  move(id: string, before: string | null): Promise<void>;
}

const defaultOrder = (presets: Preset[]) => [...presets.slice(0, 1).map((p) => p.id), BLANK, ...presets.slice(1).map((p) => p.id)];

/** `order` with `id` in front of `before` (null: at the end). */
export function moved(order: string[], id: string, before: string | null): string[] {
  if (id === before || !order.includes(id)) return order;
  const rest = order.filter((o) => o !== id);
  const at = before === null ? -1 : rest.indexOf(before);
  return at < 0 ? [...rest, id] : [...rest.slice(0, at), id, ...rest.slice(at)];
}

function presetStore(projectOnly: boolean) {
  let request = 0;
  const empty = projectOnly ? [] : [BLANK];
  return create<PresetState>()((set, get) => ({
    project: null,
    presets: [],
    order: empty,
    available: false,
    loaded: false,
    async load() {
      const current = ++request;
      const project = projectOnly ? useDashboard.getState().projectId : null;
      if (projectOnly && !project) return;
      if (project !== get().project) set({ project, presets: [], order: empty, available: false, loaded: false });
      try {
        const [found, saved] = await Promise.all([
          unwrap(api.GET('/api/presets', { params: { query: { project } } })),
          // Project presets already come sorted. Only General has a movable blank agent.
          project ? null : unwrap(api.GET('/api/preset-order')).catch(() => null),
        ]);
        if (current !== request) return;
        const presets = Array.isArray(found) ? found : [];
        const ids = presets.map((p) => p.id);
        const order = saved?.order?.filter((id) => id === BLANK || ids.includes(id)) ?? [];
        const general = order.length === ids.length + 1 ? order : defaultOrder(presets);
        set({ presets, order: project ? ids : general, available: true, loaded: true });
      } catch {
        if (current === request) set({ presets: [], order: empty, available: false, loaded: true });
      }
    },
    async move(id, before) {
      const { project, order: previous } = get();
      const order = moved(previous, id, before);
      if (order.join() === previous.join()) return;
      set({ order });
      try {
        await unwrap(api.PUT('/api/preset-order', { params: { query: { project } }, body: { order } }));
      } catch (err) {
        await get().load();
        throw err;
      }
    },
  }));
}

export const usePresets = presetStore(false);
export const useProjectPresets = presetStore(true);

/** Cards and settings see both libraries regardless of the visible palette tab. */
export function useAgentPresets() {
  const project = useDashboard((s) => s.projectId);
  const general = usePresets((s) => s.presets);
  const local = useProjectPresets((s) => s.project === project ? s.presets : null);
  return useMemo(() => local?.length ? [...general, ...local] : general, [general, local]);
}

export function findPreset(id: string | null | undefined) {
  const local = useProjectPresets.getState();
  return usePresets.getState().presets.find((p) => p.id === id)
    ?? (local.project === useDashboard.getState().projectId ? local.presets.find((p) => p.id === id) : undefined);
}

/** Create an agent from a preset in the project shown (unless the body names one). */
export function instantiatePreset(id: string, body: InstantiateRequest): Promise<GraphNode> {
  const project = body.project ?? useDashboard.getState().projectId;
  return unwrap(
    api.POST('/api/presets/{preset_id}/instantiate', {
      params: { path: { preset_id: id } },
      body: { ...body, project },
    }),
  );
}

/** Whether a preset holds a capability with options, or one only the user grants: the user decides on it at creation. */
export const asksAtCreation = (preset: Preset): boolean => (preset.capabilities ?? []).some(decidedByUser);

/**
 * Open the create dialog filled with the preset's values. `project` places it in another project
 * than the one shown; `taken` are the names in use there (the canvas only knows its own).
 */
export function openCreateFromPreset(
  preset: Preset,
  at: { parent: string | null; position: { x: number; y: number }; project?: string },
  more: { taken?: Iterable<string>; onCreated?: (node: GraphNode) => void } = {},
) {
  const { nodes, projectId, openCreateAgent } = useDashboard.getState();
  const taken = new Set(
    more.taken ?? Object.values(nodes).filter((n) => n.project === projectId).map((n) => n.name),
  );
  let name = preset.name;
  for (let i = 2; taken.has(name); i++) name = `${preset.name} ${i}`;
  openCreateAgent({ ...draftFromPreset(preset), name, ...at }, more.onCreated);
}

/** Preset look (icon, colour, logo) by preset id, for node cards. */
export function presetLooks(presets: Preset[]): Record<string, PresetLook> {
  return Object.fromEntries(presets.map((p) => [p.id, { icon: p.icon, colour: p.colour, logo: p.logo, name: p.name }]));
}
