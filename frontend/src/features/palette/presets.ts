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

interface PresetState {
  presets: Preset[];
  available: boolean;
  loaded: boolean;
  load(): Promise<void>;
}

export const usePresets = create<PresetState>()((set) => ({
  presets: [],
  available: false,
  loaded: false,
  async load() {
    try {
      const presets = await unwrap(api.GET('/api/presets'));
      set({ presets: Array.isArray(presets) ? presets : [], available: true, loaded: true });
    } catch {
      set({ presets: [], available: false, loaded: true });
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
