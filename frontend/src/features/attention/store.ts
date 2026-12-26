/**
 * Attention items (PLAN 3, 11.1): loaded from `GET /api/attention` and kept current by the
 * `attention.created` / `attention.resolved` events. WP-C owns the backend; if it fails the list is
 * simply empty (`available: false`).
 */
import { useEffect } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { ServerEvent } from '../../api/events';
import type { GraphNode, Schemas } from '../../api/types';
import { useDashboard } from '../../app/store';

export type AttentionItem = Schemas['AttentionItem'];

interface AttentionState {
  items: Record<string, AttentionItem>;
  available: boolean;
  loaded: boolean;
  /** Project whose items are listed; '' lists those of all projects. */
  project: string;
  /** Agents of projects that are not open, for the names and buttons of their items. */
  agents: Record<string, GraphNode>;
  load(): Promise<void>;
  loadAgent(id: string): Promise<void>;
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
  project: '',
  agents: {},
  async load() {
    try {
      const rows = await unwrap(api.GET('/api/attention', { params: { query: { open_only: true } } }));
      const items = Array.isArray(rows) ? rows.filter(isItem) : [];
      set({ items: Object.fromEntries(items.map((i) => [i.id, i])), available: true, loaded: true });
    } catch {
      set({ available: false, loaded: true });
    }
  },
  async loadAgent(id) {
    try {
      const node = await unwrap(api.GET('/api/nodes/{node_id}', { params: { path: { node_id: id } } }));
      set((s) => ({ agents: { ...s.agents, [id]: node as GraphNode } }));
    } catch {
      /* deleted meanwhile: its items are resolved */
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

/** Open items, newest first: of one project, or of all. */
export function openItems(items: Record<string, AttentionItem>, project = ''): AttentionItem[] {
  return Object.values(items)
    .filter((i) => !i.resolved_at && (!project || i.project === project))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/** Open item count per agent id. */
export function countsByAgent(items: Record<string, AttentionItem>): Record<string, number> {
  const out: Record<string, number> = {};
  for (const i of openItems(items)) out[i.agent] = (out[i.agent] ?? 0) + 1;
  return out;
}

/** The agent of an item, also when its project is not the open one. */
export function useItemAgent(item: AttentionItem): GraphNode | undefined {
  const here = useDashboard((s) => s.nodes[item.agent]);
  const current = useDashboard((s) => s.projectId);
  const there = useAttention((s) => s.agents[item.agent]);
  const elsewhere = !here && !!current && !!item.project && item.project !== current;
  useEffect(() => {
    if (elsewhere) void useAttention.getState().loadAgent(item.agent);
  }, [elsewhere, item.agent]);
  return here ?? (elsewhere ? there : undefined);
}
