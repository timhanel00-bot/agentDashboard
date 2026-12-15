/**
 * Transcript assembly: normalized session events (TranscriptEntry, PLAN.md 5) to chat items.
 *
 * - Entries are deduplicated and ordered by `seq`, so a reconnect that replays entries already
 *   seen, or a page that overlaps live entries, changes nothing.
 * - Consecutive `agent_text` (or `agent_thought`) chunks join into one block; anything between
 *   them (a tool call, a thought) starts a new block.
 * - `tool_call` and `tool_update` with the same id are one row, updated in place. An update that
 *   arrives before its call creates the row; the call then fills in title and input. The status
 *   is the latest update's, falling back to the call's.
 * - `permission_request` and its `permission_response` are one item; so are the `compaction`
 *   markers of one id.
 */
import type { TranscriptEntry } from '../../api/types';

export type PromptSource = 'user' | 'message' | 'wake' | 'system';

export interface Usage {
  used: number;
  size: number;
}

interface Base {
  key: string;
  /** seq of the entry that created the item (scroll anchor). */
  seq: number;
  ts: string;
}

export interface PromptItem extends Base {
  type: 'prompt';
  text: string;
  source: PromptSource;
  entry?: string;
}
export interface TextItem extends Base {
  type: 'text' | 'thought';
  text: string;
}
export interface ToolItem extends Base {
  type: 'tool';
  id: string;
  title: string;
  kind: string;
  status: string;
  input: unknown;
  output: unknown;
  /** True while only updates were seen. */
  orphan: boolean;
  /** The status came from an update (newer than the call's own status). */
  updated: boolean;
}
export interface PermissionOption {
  id: string;
  label: string;
  kind?: string;
}
export interface PermissionItem extends Base {
  type: 'permission';
  id: string;
  title: string;
  options: PermissionOption[];
  /** undefined: waiting; null: void (its turn ended); otherwise the chosen option id. */
  choice?: string | null;
}
export interface CompactionItem extends Base {
  type: 'compaction';
  id: string;
  trigger: string;
  status: string;
  before?: { used?: number; size?: number; estimated?: boolean } | null;
  after?: { used?: number | null; size?: number | null } | null;
  error?: string;
}
export interface ErrorItem extends Base {
  type: 'error';
  message: string;
}
export interface TurnEndItem extends Base {
  type: 'turn_end';
  stopReason: string;
}

export type ChatItem =
  | PromptItem
  | TextItem
  | ToolItem
  | PermissionItem
  | CompactionItem
  | ErrorItem
  | TurnEndItem;

export interface Transcript {
  items: ChatItem[];
  usage: Usage | null;
  /** Ids of permission requests still waiting for an answer. */
  pending: string[];
  /** A turn started (user_message) and has not ended yet. */
  inTurn: boolean;
}

/** Merge entry lists by seq (later copies of the same seq are ignored), sorted ascending. */
export function mergeEntries(...lists: TranscriptEntry[][]): TranscriptEntry[] {
  const bySeq = new Map<number, TranscriptEntry>();
  for (const list of lists) for (const e of list) if (!bySeq.has(e.seq)) bySeq.set(e.seq, e);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

const str = (v: unknown, fallback = ''): string => (v === undefined || v === null ? fallback : String(v));
const present = (v: unknown) => v !== undefined && v !== null && v !== '';
/** An input worth showing: agents announce a call with `{}` while its arguments still stream
 * and send them with a later update, which must not be hidden behind the empty first one. */
const hasInput = (v: unknown) =>
  present(v) && !(typeof v === 'object' && !Array.isArray(v) && Object.keys(v as object).length === 0);

export function buildTranscript(input: TranscriptEntry[]): Transcript {
  const entries = mergeEntries(input);
  const items: ChatItem[] = [];
  const tools = new Map<string, ToolItem>();
  const permissions = new Map<string, PermissionItem>();
  const compactions = new Map<string, CompactionItem>();
  let usage: Usage | null = null;
  let inTurn = false;

  for (const e of entries) {
    const data = (e.data ?? {}) as Record<string, unknown>;
    const base = { key: `${e.kind}-${e.seq}`, seq: e.seq, ts: e.ts };
    const last = items[items.length - 1];
    switch (e.kind) {
      case 'user_message':
        inTurn = true;
        items.push({
          ...base,
          type: 'prompt',
          text: str(data.text),
          source: (str(data.source) || 'user') as PromptSource,
          entry: present(data.entry) ? str(data.entry) : undefined,
        });
        break;
      case 'agent_text':
      case 'agent_thought': {
        const type = e.kind === 'agent_text' ? 'text' : 'thought';
        if (last && last.type === type) last.text += str(data.text);
        else items.push({ ...base, type, text: str(data.text) });
        break;
      }
      case 'tool_call':
      case 'tool_update': {
        const id = str(data.id, base.key);
        let tool = tools.get(id);
        if (!tool) {
          tool = {
            ...base,
            key: `tool-${id}`,
            type: 'tool',
            id,
            title: 'tool',
            kind: 'other',
            status: 'pending',
            input: undefined,
            output: undefined,
            orphan: true,
            updated: false,
          };
          tools.set(id, tool);
          items.push(tool);
        }
        if (e.kind === 'tool_call') {
          tool.title = str(data.title, tool.title);
          tool.kind = str(data.kind, tool.kind);
          if (hasInput(data.input) || tool.input === undefined) tool.input = data.input;
          if (!tool.updated && present(data.status)) tool.status = str(data.status);
          tool.orphan = false;
        } else {
          if (present(data.status)) {
            tool.status = str(data.status);
            tool.updated = true;
          }
          if (present(data.output)) tool.output = data.output;
          if (present(data.title)) tool.title = str(data.title);
          if (hasInput(data.input)) tool.input = data.input;
        }
        break;
      }
      case 'permission_request':
      case 'permission_response': {
        const id = str(data.id, base.key);
        let item = permissions.get(id);
        if (!item) {
          item = { ...base, key: `perm-${id}`, type: 'permission', id, title: 'Permission requested', options: [] };
          permissions.set(id, item);
          items.push(item);
        }
        if (e.kind === 'permission_request') {
          item.title = str(data.title, item.title);
          if (Array.isArray(data.options)) item.options = data.options as PermissionOption[];
        } else {
          item.choice = present(data.choice) ? str(data.choice) : null;
        }
        break;
      }
      case 'compaction': {
        const id = str(data.id, base.key);
        let item = compactions.get(id);
        if (!item) {
          item = { ...base, key: `compaction-${id}`, type: 'compaction', id, trigger: 'auto', status: 'started' };
          compactions.set(id, item);
          items.push(item);
        }
        item.trigger = str(data.trigger, item.trigger);
        item.status = str(data.status, item.status);
        if (data.before !== undefined) item.before = data.before as CompactionItem['before'];
        if (data.after !== undefined) item.after = data.after as CompactionItem['after'];
        if (data.error !== undefined) item.error = str(data.error);
        break;
      }
      case 'usage':
        if (typeof data.used === 'number') usage = { used: data.used, size: Number(data.size) || 0 };
        break;
      case 'error':
        items.push({ ...base, type: 'error', message: str(data.message, 'error') });
        break;
      case 'turn_end':
        inTurn = false;
        items.push({ ...base, type: 'turn_end', stopReason: str(data.stop_reason, 'end_turn') });
        break;
      default:
        break;
    }
  }
  const pending = [...permissions.values()].filter((p) => p.choice === undefined).map((p) => p.id);
  return { items, usage, pending, inTurn };
}

/** Short one-line rendering of a tool's input or output. */
export function preview(value: unknown, max = 120): string {
  if (!present(value)) return '';
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  const line = text.replace(/\s+/g, ' ').trim();
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

export function formatValue(value: unknown): string {
  if (!present(value)) return '';
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2);
}

export const SOURCE_LABEL: Record<PromptSource, string> = {
  user: 'You',
  message: 'Network message',
  wake: 'Wake timer',
  system: 'System',
};
