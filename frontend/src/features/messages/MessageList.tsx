import { useState } from 'react';
import { useDashboard } from '../../app/store';
import { Badge, Button } from '../../ui';
import { Attachments } from './Attachments';
import type { DeliveryState, Message } from './store';

const TONE: Record<DeliveryState, 'neutral' | 'accent' | 'success' | 'danger'> = {
  queued: 'neutral',
  delivered: 'accent',
  read: 'success',
  failed: 'danger',
};

export function formatTime(ts: string): string {
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return '';
  const today = new Date().toDateString() === date.toDateString();
  return today
    ? date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : date.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function useNames() {
  const nodes = useDashboard((s) => s.nodes);
  const channels = useDashboard((s) => s.channels);
  return {
    node: (id: string) => (id === 'user' ? 'You' : (nodes[id]?.name ?? id)),
    channel: (id: string | null) => (id ? (channels[id]?.name ?? id) : 'direct'),
  };
}

export function MessageItem({
  message,
  perspective,
  onReply,
}: {
  message: Message;
  /** Agent whose view this is: shows "to" / "from" relative to it. */
  perspective?: string;
  onReply?: (message: Message) => void;
}) {
  const names = useNames();
  const [open, setOpen] = useState(false);
  const long = message.body.length > 400 || message.body.split('\n').length > 8;
  const outgoing = perspective !== undefined && message.sender === perspective;
  // A broadcast (PLAN.md 11.6) is one message with many recipients: name the count, not the list.
  const recipients = message.broadcast
    ? `broadcast to ${message.recipients.length} agents`
    : message.recipients.map(names.node).join(', ');
  return (
    <li className={`ad-msg ${outgoing ? 'ad-msg--out' : ''}`} data-testid="message">
      <div className="ad-msg__head">
        <span className="ad-msg__who">
          {perspective === undefined
            ? `${names.node(message.sender)} → ${recipients}`
            : outgoing
              ? message.broadcast
                ? recipients
                : `to ${recipients}`
              : `from ${names.node(message.sender)}${message.broadcast ? ' (broadcast)' : ''}`}
        </span>
        <Badge tone="accent" title={message.broadcast ? 'broadcast' : 'channel'}>
          {message.broadcast ? 'broadcast' : names.channel(message.channel)}
        </Badge>
        <span className="ad-msg__time" title={message.created_at}>
          {formatTime(message.created_at)}
        </span>
      </div>
      {message.reply_to && <div className="ad-msg__reply">reply to {message.reply_to}</div>}
      <div className={`ad-msg__body ${open || !long ? '' : 'ad-msg__body--clamped'}`}>{message.body}</div>
      <Attachments messageId={message.id} files={message.attachments} />
      <div className="ad-msg__foot">
        {Object.entries(message.delivery).map(([recipient, state]) => (
          <Badge key={recipient} tone={TONE[state]} title={`delivery to ${names.node(recipient)}`}>
            {message.recipients.length > 1 ? `${names.node(recipient)}: ${state}` : state}
          </Badge>
        ))}
        <span className="ad-spacer" />
        {long && (
          <Button size="sm" variant="ghost" onClick={() => setOpen(!open)}>
            {open ? 'Less' : 'More'}
          </Button>
        )}
        {onReply && (
          <Button size="sm" variant="ghost" onClick={() => onReply(message)}>
            Reply
          </Button>
        )}
      </div>
    </li>
  );
}
