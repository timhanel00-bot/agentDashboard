/**
 * Subagents (PLAN.md 11.4): helpers an agent spawned inside its own task. They are not graph
 * nodes; this store keeps them apart from the network and follows `subagent.*` events.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas, TranscriptEntry } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';

export type Subagent = Schemas['SubagentNode'];
export type SubagentRelay = Schemas['SubagentRelay'];

export const isLive = (s: Subagent) => s.state === 'working' || s.state === 'waiting';

interface SubagentState {
  byId: Record<string, Subagent>;
  /** Transcripts of opened subagents, by subagent id. */
  transcripts: Record<string, TranscriptEntry[]>;
  /** Parents whose finished subagents are shown on the canvas. */
  showFinished: Record<string, boolean>;
  load(): Promise<void>;
  upsert(s: Subagent): void;
  remove(id: string): void;
  loadTranscript(id: string): Promise<void>;
  addEntry(e: TranscriptEntry): void;
  toggleFinished(parent: string): void;
}

export const useSubagents = create<SubagentState>()((set, get) => ({
  byId: {},
  transcripts: {},
  showFinished: {},
  async load() {
    const list = await unwrap(api.GET('/api/subagents'));
    set({ byId: Object.fromEntries(list.map((s) => [s.id, s])) });
  },
  upsert(s) {
    set((st) => ({ byId: { ...st.byId, [s.id]: s } }));
  },
  remove(id) {
    set((st) => {
      const byId = { ...st.byId };
      delete byId[id];
      return { byId };
    });
  },
  async loadTranscript(id) {
    const rows = await unwrap(api.GET('/api/subagents/{sub_id}/transcript', { params: { path: { sub_id: id } } }));
    set((st) => ({ transcripts: { ...st.transcripts, [id]: rows } }));
  },
  addEntry(e) {
    const current = get().transcripts[e.agent];
    if (!current) return;
    if (current.some((r) => r.seq === e.seq)) return;
    set((st) => ({ transcripts: { ...st.transcripts, [e.agent]: [...current, e] } }));
  },
  toggleFinished(parent) {
    set((st) => ({ showFinished: { ...st.showFinished, [parent]: !st.showFinished[parent] } }));
  },
}));

/** Subagents of `parent` (the agent): live ones first, in start order. */
export function subagentsOf(byId: Record<string, Subagent>, parent: string): Subagent[] {
  return Object.values(byId)
    .filter((s) => s.parent_agent === parent)
    .sort((a, b) => a.started_at.localeCompare(b.started_at));
}

let wired = false;
export function wireSubagentEvents(): void {
  if (wired) return;
  wired = true;
  const store = () => useSubagents.getState();
  onEvent('subagent.created', (e) => store().upsert(e.data as Subagent));
  onEvent('subagent.updated', (e) => store().upsert(e.data as Subagent));
  onEvent('subagent.deleted', (e) => store().remove((e.data as { id: string }).id));
  onEvent('session.event', (e) => store().addEntry(e.data as TranscriptEntry));
  let previous = useDashboard.getState().connection;
  const reload = () => void store().load().catch(() => undefined);
  reload();
  useDashboard.subscribe((s) => {
    if (s.connection === 'open' && previous !== 'open') {
      reload();
      for (const id of Object.keys(store().transcripts)) void store().loadTranscript(id).catch(() => undefined);
    }
    previous = s.connection;
  });
}
