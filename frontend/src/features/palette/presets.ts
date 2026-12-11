/**
 * Presets for the palette (PLAN 11.1, WP-D backend). If `GET /api/presets` fails (backend
 * package missing or broken) the store reports `available: false` and the palette offers only
 * the blank agent.
 */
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

export const usePresets = create<PresetState>()((set, get) => ({
  presets: [],
  order: [BLANK],
  available: false,
  loaded: false,
  async load() {
    try {
      const [found, saved] = await Promise.all([
        unwrap(api.GET('/api/presets')),
        unwrap(api.GET('/api/preset-order')).catch(() => null), // the palette works without it
      ]);
      const presets = Array.isArray(found) ? found : [];
      const ids = new Set([BLANK, ...presets.map((p) => p.id)]);
      const order = (saved?.order ?? []).filter((id) => ids.has(id));
      set({ presets, order: order.length === ids.size ? order : defaultOrder(presets), available: true, loaded: true });
    } catch {
      set({ presets: [], order: [BLANK], available: false, loaded: true });
    }
  },
  async move(id, before) {
    const order = moved(get().order, id, before);
    if (order.join() === get().order.join()) return;
    set({ order });
    try {
      await unwrap(api.PUT('/api/preset-order', { body: { order } }));
    } catch (err) {
      await get().load();
      throw err;
    }
  },
}));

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
