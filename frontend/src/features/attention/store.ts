/**
 * Attention items (PLAN 3, 11.1): loaded from `GET /api/attention` and kept current by the
 * `attention.created` / `attention.resolved` events. WP-C owns the backend; if it fails the list is
 * simply empty (`available: false`).
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { ServerEvent } from '../../api/events';
import type { Schemas } from '../../api/types';
import { useDashboard } from '../../app/store';

export type AttentionItem = Schemas['AttentionItem'];

interface AttentionState {
  items: Record<string, AttentionItem>;
  available: boolean;
  loaded: boolean;
  load(): Promise<void>;
  resolve(id: string): Promise<void>;
  apply(event: ServerEvent): void;
}

function isItem(value: unknown): value is AttentionItem {
  return Boolean(value && typeof value === 'object' && 'id' in value && 'agent' in value);
}

export const useAttention = create<AttentionState>()((set, get) => ({
  items: {},
  available: false,
  loaded: false,
  async load() {
    try {
      // Every project's items: the views show those of the project shown (openItems).
      const rows = await unwrap(api.GET('/api/attention', { params: { query: { open_only: true } } }));
      const items = Array.isArray(rows) ? rows.filter(isItem) : [];
      set({ items: Object.fromEntries(items.map((i) => [i.id, i])), available: true, loaded: true });
    } catch {
      set({ available: false, loaded: true });
    }
  },
  async resolve(id) {
    const item: unknown = await unwrap(api.POST('/api/attention/{item_id}/resolve', { params: { path: { item_id: id } } }));
    set((s) => ({ items: { ...s.items, [id]: isItem(item) ? item : { ...s.items[id], resolved_at: new Date().toISOString() } } }));
  },
  apply(event) {
    const data = event.data;
    const item = isItem(data) ? data : isItem((data as { item?: unknown })?.item) ? (data as { item: AttentionItem }).item : null;
    if (!item) {
      // Unknown payload shape: reload rather than guess.
      void get().load();
      return;
    }
    const next = event.type === 'attention.resolved' && !item.resolved_at ? { ...item, resolved_at: event.ts } : item;
    set((s) => ({ items: { ...s.items, [next.id]: next }, available: true }));
  },
}));

/** Items of the project shown (all of them before the projects are loaded). */
function inProject(item: AttentionItem): boolean {
  const project = useDashboard.getState().projectId;
  return !project || !item.project || item.project === project;
}

export function openItems(items: Record<string, AttentionItem>): AttentionItem[] {
  return Object.values(items)
    .filter((i) => !i.resolved_at && inProject(i))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/** Open item count per agent id. */
export function countsByAgent(items: Record<string, AttentionItem>): Record<string, number> {
  const out: Record<string, number> = {};
  for (const i of openItems(items)) out[i.agent] = (out[i.agent] ?? 0) + 1;
  return out;
}
