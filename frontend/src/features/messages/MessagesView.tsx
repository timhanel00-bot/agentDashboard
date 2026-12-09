/** Network-wide message log with filters, live delivery state and a composer for the user. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { isAgent } from '../../api/types';
import type { ViewParams } from '../../app/store';
import { useDashboard } from '../../app/store';
import { Button, EmptyState, ErrorText, Select, TextArea } from '../../ui';
import { MessageItem, formatTime, useNames } from './MessageList';
import { selectMessages, sendAsUser, useMessages, wireMessageEvents, type Message } from './store';

function Composer({ initialTarget, replyTo, onSent, clearReply }: {
  initialTarget: string;
  replyTo: Message | null;
  onSent: () => void;
  clearReply: () => void;
}) {
  const nodes = useDashboard((s) => s.nodes);
  const channels = useDashboard((s) => s.channels);
  const names = useNames();
  const [target, setTarget] = useState(initialTarget);
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => setTarget(initialTarget), [initialTarget]);
  useEffect(() => {
    if (replyTo) setTarget(replyTo.channel ?? replyTo.sender);
  }, [replyTo]);

  const options = useMemo(() => {
    const chans = Object.values(channels)
      .filter((c) => c.open)
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((c) => ({ value: c.id, label: `Channel ${c.name}${c.kind === 'dynamic' ? ' (dynamic)' : ''}` }));
    const agents = Object.values(nodes)
      .filter(isAgent)
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((a) => ({ value: a.id, label: `Agent ${a.name}` }));
    return [{ value: '', label: 'Send to…' }, ...chans, ...agents];
  }, [channels, nodes]);

  const send = async () => {
    if (!target || !body.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await sendAsUser(target, body, replyTo?.id);
      setBody('');
      clearReply();
      onSent();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ad-msg-composer">
      {replyTo && (
        <div className="ad-msg-composer__reply">
          Replying to {names.node(replyTo.sender)} ({formatTime(replyTo.created_at)})
          <Button size="sm" variant="ghost" onClick={clearReply}>
            Cancel
          </Button>
        </div>
      )}
      <div className="ad-row">
        <Select aria-label="Recipient" value={target} options={options} onChange={(e) => setTarget(e.target.value)} />
      </div>
      <TextArea
        aria-label="Message"
        rows={3}
        placeholder="Message (Ctrl+Enter sends)"
        value={body}
        onChange={(e) => setBody(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void send();
        }}
      />
      <div className="ad-row">
        {error ? <ErrorText error={error} /> : null}
        <span className="ad-spacer" />
        <Button variant="primary" disabled={busy || !target || !body.trim()} onClick={() => void send()}>
          Send
        </Button>
      </div>
    </div>
  );
}

export function MessagesView({ params }: { params: ViewParams }) {
  const nodes = useDashboard((s) => s.nodes);
  const channels = useDashboard((s) => s.channels);
  const byId = useMessages((s) => s.byId);
  const rejections = useMessages((s) => s.rejections);
  const names = useNames();
  const [agent, setAgent] = useState(params.agent ?? '');
  const [channel, setChannel] = useState(params.channel ?? '');
  const [error, setError] = useState<unknown>(null);
  const [replyTo, setReplyTo] = useState<Message | null>(null);
  const listEnd = useRef<HTMLLIElement>(null);

  useEffect(() => setAgent(params.agent ?? ''), [params.agent]);
  useEffect(() => setChannel(params.channel ?? ''), [params.channel]);
  useEffect(() => {
    wireMessageEvents();
    useMessages
      .getState()
      .load({ agent: agent || undefined, channel: channel || undefined })
      .then(() => setError(null))
      .catch(setError);
  }, [agent, channel]);

  const messages = useMemo(
    () => selectMessages(byId, { agent: agent || undefined, channel: channel || undefined }),
    [byId, agent, channel],
  );
  // Braces matter: scrollIntoView returns a Promise in current browsers, and an effect must not
  // return anything but a cleanup function.
  useEffect(() => {
    listEnd.current?.scrollIntoView?.({ block: 'end' });
  }, [messages.length]);

  const agentOptions = [
    { value: '', label: 'All agents' },
    { value: 'user', label: 'You (user)' },
    ...Object.values(nodes)
      .filter(isAgent)
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((a) => ({ value: a.id, label: a.name })),
  ];
  const knownChannels = new Set(Object.keys(channels));
  for (const m of Object.values(byId)) if (m.channel) knownChannels.add(m.channel);
  const channelOptions = [
    { value: '', label: 'All channels' },
    ...[...knownChannels]
      .map((id) => ({ value: id, label: channels[id] ? channels[id].name : `${id} (removed)` }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  ];
  const shownRejections = rejections.filter((r) => !agent || r.agent === agent);

  return (
    <div className="ad-messages">
      <div className="ad-row ad-messages__filters">
        <Select aria-label="Filter by agent" value={agent} options={agentOptions} onChange={(e) => setAgent(e.target.value)} />
        <Select
          aria-label="Filter by channel"
          value={channel}
          options={channelOptions}
          onChange={(e) => setChannel(e.target.value)}
        />
      </div>
      {error ? <ErrorText error={error} /> : null}
      {shownRejections.length > 0 && (
        <details className="ad-messages__rejections">
          <summary>{shownRejections.length} rejected outbox entr{shownRejections.length === 1 ? 'y' : 'ies'}</summary>
          <ul>
            {shownRejections.map((r, i) => (
              <li key={`${r.ts}-${i}`}>
                {formatTime(r.ts)} {names.node(r.agent)}: <code>{r.file}</code> — {r.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
      {messages.length === 0 ? (
        <EmptyState>No messages{agent || channel ? ' for this filter' : ' yet'}.</EmptyState>
      ) : (
        <ul className="ad-msg-list">
          {messages.map((m) => (
            <MessageItem key={m.id} message={m} onReply={setReplyTo} />
          ))}
          <li ref={listEnd} aria-hidden className="ad-msg-list__end" />
        </ul>
      )}
      <Composer
        initialTarget={channel || (agent && agent !== 'user' ? agent : '')}
        replyTo={replyTo}
        clearReply={() => setReplyTo(null)}
        onSent={() => undefined}
      />
    </div>
  );
}
