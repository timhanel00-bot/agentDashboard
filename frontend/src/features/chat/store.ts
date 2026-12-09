/**
 * Chat state per agent (own zustand store, PLAN.md / DEVELOPING.md "Frontend").
 *
 * - Transcript: the newest page from `GET /api/agents/{id}/history`, older pages on demand, and
 *   live `session.event` entries, merged by seq. On WebSocket reconnect the newest page is loaded
 *   again and merged, so entries missed while disconnected appear and replays change nothing.
 * - Queue and current turn from `GET /status` and `session.queue` events.
 * - Context usage from `GET /context`, refreshed on usage, turn end and compaction entries.
 * - Messages to and from the agent from `GET /api/messages?agent=` (WP-C) and `message` events;
 *   an empty list when that endpoint does not exist yet.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { QueueEntry, Schemas, TranscriptEntry } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';
import { mergeEntries } from './transcript';

export type ContextUsage = Schemas['ContextUsage'];

export const PAGE_SIZE = 300;

export interface ChatMessage {
  id: string;
  channel: string | null;
  sender: string;
  recipients: string[];
  body: string;
  reply_to?: string | null;
  // One message to many agents (PLAN.md 11.6); older payloads lack it.
  broadcast?: boolean;
  created_at: string;
  delivery?: Record<string, string>;
  // Files sent with the message (PLAN.md 11.9); older payloads lack it.
  attachments?: { name: string; size: number; expired?: boolean }[];
}

export interface AgentChat {
  entries: TranscriptEntry[];
  hasMore: boolean;
  loadingOlder: boolean;
  loaded: boolean;
  queue: QueueEntry[];
  current: QueueEntry | null;
  context: ContextUsage | null;
  messages: ChatMessage[];
  /** False while `GET /api/messages` is unavailable (WP-C not there yet). */
  messagesAvailable: boolean;
  error: unknown;
}

const empty = (): AgentChat => ({
  entries: [],
  hasMore: false,
  loadingOlder: false,
  loaded: false,
  queue: [],
  current: null,
  context: null,
  messages: [],
  messagesAvailable: false,
  error: null,
});

interface ChatState {
  chats: Record<string, AgentChat>;
  /** Agents whose chat is mounted (reference count); only those follow live events. */
  open: Record<string, number>;
  attach(agentId: string): () => void;
  loadLatest(agentId: string): Promise<void>;
  loadOlder(agentId: string): Promise<boolean>;
  refreshStatus(agentId: string): Promise<void>;
  refreshContext(agentId: string): Promise<void>;
  loadMessages(agentId: string): Promise<void>;
  addEntry(entry: TranscriptEntry): void;
  setQueue(agentId: string, queue: QueueEntry[]): void;
  addMessage(message: ChatMessage): void;
}

export const useChat = create<ChatState>()((set, get) => {
  const patch = (agentId: string, fn: (c: AgentChat) => Partial<AgentChat>) =>
    set((s) => {
      const chat = s.chats[agentId] ?? empty();
      return { chats: { ...s.chats, [agentId]: { ...chat, ...fn(chat) } } };
    });

  return {
    chats: {},
    open: {},

    attach(agentId) {
      set((s) => ({ open: { ...s.open, [agentId]: (s.open[agentId] ?? 0) + 1 } }));
      const chat = get().chats[agentId];
      if (!chat?.loaded) void get().loadLatest(agentId);
      void get().refreshStatus(agentId);
      void get().refreshContext(agentId);
      void get().loadMessages(agentId);
      return () =>
        set((s) => {
          const open = { ...s.open, [agentId]: (s.open[agentId] ?? 1) - 1 };
          if (open[agentId] <= 0) delete open[agentId];
          return { open };
        });
    },

    async loadLatest(agentId) {
      try {
        const page = await unwrap(
          api.GET('/api/agents/{agent_id}/history', {
            params: { path: { agent_id: agentId }, query: { limit: PAGE_SIZE } },
          }),
        );
        patch(agentId, (c) => {
          const known = c.entries[c.entries.length - 1]?.seq ?? 0;
          const first = page.entries[0]?.seq ?? 0;
          if (!c.loaded || (page.has_more && first > known)) {
            // First load, or more was missed than one page holds: start over from this page
            // (merging would leave a hole), older pages load on demand.
            return { entries: page.entries, hasMore: page.has_more, loaded: true, error: null };
          }
          return { entries: mergeEntries(c.entries, page.entries), loaded: true, error: null };
        });
      } catch (error) {
        patch(agentId, () => ({ error, loaded: true }));
      }
    },

    async loadOlder(agentId) {
      const chat = get().chats[agentId];
      if (!chat || !chat.hasMore || chat.loadingOlder) return false;
      patch(agentId, () => ({ loadingOlder: true }));
      try {
        const page = await unwrap(
          api.GET('/api/agents/{agent_id}/history', {
            params: {
              path: { agent_id: agentId },
              query: { limit: PAGE_SIZE, before: chat.entries[0]?.seq },
            },
          }),
        );
        patch(agentId, (c) => ({
          entries: mergeEntries(page.entries, c.entries),
          hasMore: page.has_more,
          loadingOlder: false,
        }));
        return page.entries.length > 0;
      } catch (error) {
        patch(agentId, () => ({ loadingOlder: false, error }));
        return false;
      }
    },

    async refreshStatus(agentId) {
      try {
        const status = await unwrap(
          api.GET('/api/agents/{agent_id}/status', { params: { path: { agent_id: agentId } } }),
        );
        patch(agentId, () => ({ queue: status.queue, current: status.current ?? null }));
      } catch {
        // The header shows the node state from the dashboard store anyway.
      }
    },

    async refreshContext(agentId) {
      try {
        const context = await unwrap(
          api.GET('/api/agents/{agent_id}/context', { params: { path: { agent_id: agentId } } }),
        );
        patch(agentId, () => ({ context }));
      } catch {
        patch(agentId, () => ({ context: null }));
      }
    },

    async loadMessages(agentId) {
      try {
        const response = await fetch(`/api/messages?agent=${encodeURIComponent(agentId)}`);
        if (!response.ok) throw new Error(String(response.status));
        const body = (await response.json()) as unknown;
        const list = Array.isArray(body)
          ? body
          : Array.isArray((body as { messages?: unknown }).messages)
            ? (body as { messages: unknown[] }).messages
            : [];
        const messages = (list as ChatMessage[]).filter((m) => m && typeof m.id === 'string');
        patch(agentId, (c) => ({ messages: mergeMessages(c.messages, messages), messagesAvailable: true }));
      } catch {
        patch(agentId, () => ({ messagesAvailable: false }));
      }
    },

    addEntry(entry) {
      if (!get().chats[entry.agent]?.loaded) return;
      patch(entry.agent, (c) => {
        const last = c.entries[c.entries.length - 1];
        if (last && last.seq >= entry.seq) {
          if (c.entries.some((e) => e.seq === entry.seq)) return {};
          return { entries: mergeEntries(c.entries, [entry]) };
        }
        const current = entry.kind === 'turn_end' ? null : c.current;
        return { entries: [...c.entries, entry], current };
      });
      if (['usage', 'turn_end', 'compaction'].includes(entry.kind)) void get().refreshContext(entry.agent);
      if (entry.kind === 'user_message') void get().refreshStatus(entry.agent);
    },

    setQueue(agentId, queue) {
      patch(agentId, () => ({ queue }));
    },

    addMessage(message) {
      const touched = [message.sender, ...(message.recipients ?? [])];
      for (const agentId of touched) {
        if (get().chats[agentId]) patch(agentId, (c) => ({ messages: mergeMessages(c.messages, [message]) }));
      }
    },
  };
});

export function mergeMessages(current: ChatMessage[], incoming: ChatMessage[]): ChatMessage[] {
  const byId = new Map(current.map((m) => [m.id, m]));
  for (const m of incoming) byId.set(m.id, { ...byId.get(m.id), ...m });
  return [...byId.values()].sort((a, b) => a.created_at.localeCompare(b.created_at));
}

function asMessage(data: unknown): ChatMessage | null {
  const m = (data && typeof data === 'object' && 'message' in data ? (data as { message: unknown }).message : data) as
    | ChatMessage
    | undefined;
  return m && typeof m.id === 'string' && typeof m.sender === 'string' ? m : null;
}

let wired = false;

/** Subscribe the chat store to server events once (called from the feature's index). */
export function wireChatEvents(): void {
  if (wired) return;
  wired = true;
  onEvent('session.event', (event) => useChat.getState().addEntry(event.data as TranscriptEntry));
  onEvent('session.queue', (event) => {
    const { agent, queue } = event.data as { agent: string; queue: QueueEntry[] };
    if (useChat.getState().chats[agent]) useChat.getState().setQueue(agent, queue);
  });
  onEvent('message', (event) => {
    const message = asMessage(event.data);
    if (message) useChat.getState().addMessage(message);
  });
  // After a reconnect, catch up on whatever was missed while the socket was down.
  let previous = useDashboard.getState().connection;
  useDashboard.subscribe((state) => {
    if (state.connection === 'open' && previous !== 'open') {
      const chat = useChat.getState();
      for (const agentId of Object.keys(chat.open)) {
        void chat.loadLatest(agentId);
        void chat.refreshStatus(agentId);
        void chat.refreshContext(agentId);
        void chat.loadMessages(agentId);
      }
    }
    previous = state.connection;
  });
}
