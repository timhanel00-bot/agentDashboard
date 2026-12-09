/**
 * Messages store (WP-C): every message the dashboard has seen, fed by `GET /api/messages` and
 * the `message` / `message.delivery` events (both carry a full Message), plus outbox rejections
 * (`messaging.rejected`).
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';

export type Message = Schemas['Message'];
export type DeliveryState = Message['delivery'][string];

export interface Rejection {
  agent: string;
  file: string;
  reason: string;
  ts: string;
}

export interface MessageFilter {
  agent?: string;
  channel?: string;
}

interface MessagesState {
  byId: Record<string, Message>;
  rejections: Rejection[];
  upsert(messages: Message[]): void;
  load(filter?: MessageFilter, limit?: number): Promise<void>;
  addRejection(rejection: Rejection): void;
}

export const useMessages = create<MessagesState>()((set) => ({
  byId: {},
  rejections: [],
  upsert(messages) {
    if (!messages.length) return;
    set((s) => {
      const byId = { ...s.byId };
      for (const m of messages) byId[m.id] = m;
      return { byId };
    });
  },
  async load(filter = {}, limit = 300) {
    const project = useDashboard.getState().projectId;
    const query: { agent?: string; channel?: string; limit: number; project?: string } = { limit };
    if (project) query.project = project;
    if (filter.agent) query.agent = filter.agent;
    if (filter.channel) query.channel = filter.channel;
    const messages = await unwrap(api.GET('/api/messages', { params: { query } }));
    useMessages.getState().upsert(messages);
  },
  addRejection(rejection) {
    set((s) => ({ rejections: [...s.rejections.slice(-49), rejection] }));
  },
}));

/** Whether a message belongs to the project shown: its own, or one that reached one of its
 * agents over a cross-project channel (PLAN.md 11.3). */
function shown(m: Message): boolean {
  const { projectId, nodes } = useDashboard.getState();
  if (!projectId || !m.project || m.project === projectId) return true;
  return m.sender in nodes || m.recipients.some((r) => r in nodes);
}

/** Chronological, filtered list. */
export function selectMessages(byId: Record<string, Message>, filter: MessageFilter = {}): Message[] {
  return Object.values(byId)
    .filter(shown)
    .filter((m) => !filter.agent || m.sender === filter.agent || m.recipients.includes(filter.agent))
    .filter((m) => !filter.channel || m.channel === filter.channel)
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
}

let wired = false;
/** Subscribe to the server events once (called from the feature's index). */
export function wireMessageEvents(): void {
  if (wired) return;
  wired = true;
  onEvent('message', (event) => useMessages.getState().upsert([event.data as Message]));
  onEvent('messaging.rejected', (event) => {
    const data = event.data as Omit<Rejection, 'ts'>;
    useMessages.getState().addRejection({ ...data, ts: event.ts });
  });
}

/** Send as the user on a channel (id or name) or to an agent or group (id or name). */
export async function sendAsUser(target: string, body: string, replyTo?: string): Promise<Message> {
  const message = await unwrap(
    api.POST('/api/messages', {
      body: { target, body, reply_to: replyTo ?? null, project: useDashboard.getState().projectId },
    }),
  );
  useMessages.getState().upsert([message]);
  return message;
}
