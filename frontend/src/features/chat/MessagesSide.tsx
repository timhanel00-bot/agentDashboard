/** Side list: messages from other agents to this agent and what it sent (WP-C data). */
import { useState } from 'react';
import { ArrowDownLeft, ArrowUpRight, Crosshair } from 'lucide-react';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState } from '../../ui';
import { Attachments } from '../messages/Attachments';
import type { ChatMessage } from './store';

function when(ts: string): string {
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return '';
  const today = new Date().toDateString() === date.toDateString();
  return today
    ? date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : date.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function MessageRow({
  agentId,
  message,
  onJump,
}: {
  agentId: string;
  message: ChatMessage;
  onJump: (message: ChatMessage) => void;
}) {
  const nodes = useDashboard((s) => s.nodes);
  const channels = useDashboard((s) => s.channels);
  const [open, setOpen] = useState(false);
  const outgoing = message.sender === agentId;
  const name = (id: string) => (id === 'user' ? 'You' : (nodes[id]?.name ?? id));
  const channel = message.broadcast
    ? 'broadcast'
    : message.channel
      ? (channels[message.channel]?.name ?? message.channel)
      : 'direct';
  const peers = outgoing
    ? message.broadcast
      ? `${message.recipients.length} agents`
      : message.recipients.map(name).join(', ') || '—'
    : name(message.sender);
  const state = message.delivery?.[outgoing ? (message.recipients[0] ?? '') : agentId];
  const long = message.body.length > 240 || message.body.split('\n').length > 4;
  return (
    <li className={`ad-chat-msg ${outgoing ? 'ad-chat-msg--out' : 'ad-chat-msg--in'}`}>
      <div className="ad-chat-msg__head">
        {outgoing ? <ArrowUpRight size={13} aria-label="sent" /> : <ArrowDownLeft size={13} aria-label="received" />}
        <span className="ad-chat-msg__peer">{outgoing ? `to ${peers}` : peers}</span>
        <Badge tone="accent" title="channel">
          {channel}
        </Badge>
        <span className="ad-chat-faint ad-chat-msg__time">{when(message.created_at)}</span>
      </div>
      <div className={`ad-chat-msg__body ${open || !long ? '' : 'ad-chat-msg__body--clamped'}`}>{message.body}</div>
      <Attachments messageId={message.id} files={message.attachments} />
      <div className="ad-chat-msg__foot">
        {state && <span className="ad-chat-faint">{state}</span>}
        {long && (
          <Button size="sm" variant="ghost" onClick={() => setOpen(!open)}>
            {open ? 'Less' : 'More'}
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => onJump(message)} title="Show where this happened in the transcript">
          <Crosshair size={13} /> In chat
        </Button>
      </div>
    </li>
  );
}

export function MessagesSide({
  width,
  agentId,
  messages,
  available,
  onJump,
}: {
  /** Width beside the chat; unset when the list sits below it. */
  width?: number;
  agentId: string;
  messages: ChatMessage[];
  available: boolean;
  onJump: (message: ChatMessage) => void;
}) {
  const [filter, setFilter] = useState<'all' | 'in' | 'out'>('all');
  const shown = messages
    .filter((m) => filter === 'all' || (filter === 'out') === (m.sender === agentId))
    .slice()
    .reverse();
  return (
    <aside className="ad-chat-side" aria-label="messages" style={width === undefined ? undefined : { width }}>
      <div className="ad-chat-side__head">
        <strong>Messages</strong>
        <div className="ad-chat-side__filter" role="group" aria-label="filter messages">
          {(['all', 'in', 'out'] as const).map((f) => (
            <Button key={f} size="sm" variant={filter === f ? 'primary' : 'ghost'} onClick={() => setFilter(f)}>
              {f === 'all' ? 'All' : f === 'in' ? 'Received' : 'Sent'}
            </Button>
          ))}
        </div>
      </div>
      {shown.length === 0 ? (
        <EmptyState>{available ? 'No messages yet.' : 'Messaging is not available yet.'}</EmptyState>
      ) : (
        <ul className="ad-chat-side__list">
          {shown.map((m) => (
            <MessageRow key={m.id} agentId={agentId} message={m} onJump={onJump} />
          ))}
        </ul>
      )}
    </aside>
  );
}
