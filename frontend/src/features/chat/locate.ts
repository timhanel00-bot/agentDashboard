/**
 * Where in the transcript did a message happen?
 *
 * - Received: the first network prompt (`user_message` with source `message`) at or after the
 *   message's creation; preferring one that names its id or contains the start of its body
 *   (PLAN.md 4.3: the nudge inlines the bodies), else the first such prompt after it.
 * - Sent: the last transcript item at or before its creation (the turn that sent it).
 * Returns the seq of the item to show, or null when the loaded transcript does not reach it.
 */
import type { ChatItem } from './transcript';
import type { ChatMessage } from './store';

const t = (ts: string) => {
  const v = Date.parse(ts);
  return Number.isNaN(v) ? 0 : v;
};

export function locateMessage(items: ChatItem[], message: ChatMessage, agentId: string): number | null {
  const at = t(message.created_at);
  if (message.sender === agentId) {
    let found: number | null = null;
    for (const item of items) {
      if (t(item.ts) <= at) found = item.seq;
      else break;
    }
    return found;
  }
  const candidates = items.filter((i) => i.type === 'prompt' && i.source === 'message' && t(i.ts) >= at - 1000);
  const snippet = message.body.trim().slice(0, 60);
  const exact = candidates.find(
    (i) => i.type === 'prompt' && (i.text.includes(message.id) || (snippet && i.text.includes(snippet))),
  );
  return (exact ?? candidates[0])?.seq ?? null;
}

/** The item showing entry `seq`: the last item created at or before it. */
export function itemForSeq(items: ChatItem[], seq: number): ChatItem | null {
  let found: ChatItem | null = null;
  for (const item of items) {
    if (item.seq <= seq) found = item;
    else break;
  }
  return found;
}
