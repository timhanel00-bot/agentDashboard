/**
 * Presets, capabilities and the control audit (WP-D). The palette (WP-A) keeps its own preset
 * store; the agent settings (WP-A) can use `useCapabilities` for the capabilities editor:
 *
 *   const { capabilities } = useCapabilities();   // [{id, description, operations}]
 *   useEffect(() => void useCapabilities.getState().load(), []);
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';

export type PresetInfo = Schemas['Preset'];
export type CapabilityInfo = Schemas['CapabilityInfo'];
export type AuditEntry = Schemas['AuditEntry'];

export const presetsApi = {
  list: (project: string | null) => unwrap(api.GET('/api/presets', { params: { query: { project } } })),
  capabilities: () => unwrap(api.GET('/api/capabilities')),
  audit: (query: { agent?: string; outcome?: string; limit?: number } = {}) =>
    unwrap(api.GET('/api/control/audit', { params: { query } })),
};

interface CapabilitiesState {
  capabilities: CapabilityInfo[];
  loaded: boolean;
  load(): Promise<void>;
}

export const useCapabilities = create<CapabilitiesState>((set, get) => ({
  capabilities: [],
  loaded: false,
  async load() {
    if (get().loaded) return;
    try {
      set({ capabilities: await presetsApi.capabilities(), loaded: true });
    } catch {
      set({ loaded: true });
    }
  },
}));
