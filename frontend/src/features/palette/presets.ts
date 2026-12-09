/**
 * Presets for the palette (PLAN 11.1, WP-D backend). If `GET /api/presets` fails (backend
 * package missing or broken) the store reports `available: false` and the palette offers only
 * the blank agent.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { GraphNode, Schemas } from '../../api/types';
import { useDashboard } from '../../app/store';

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

/** Preset look (icon and colour) by preset id, for node cards. */
export function presetLooks(presets: Preset[]): Record<string, { icon?: string | null; colour?: string | null; name: string }> {
  return Object.fromEntries(presets.map((p) => [p.id, { icon: p.icon, colour: p.colour, name: p.name }]));
}
