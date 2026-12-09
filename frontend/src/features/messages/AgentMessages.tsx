/**
 * Reusable: the messages one agent sent or received, live.
 *
 *   import { AgentMessages, useAgentMessages } from '../messages/AgentMessages';
 *   <AgentMessages agentId={id} />            // compact list, newest at the bottom
 *   const { messages, loading, error } = useAgentMessages(id);
 */
import { useEffect, useMemo, useState } from 'react';
import { EmptyState, ErrorText, Spinner } from '../../ui';
import { MessageItem } from './MessageList';
import { selectMessages, useMessages, wireMessageEvents, type Message } from './store';

export function useAgentMessages(agentId: string, limit = 200) {
  const byId = useMessages((s) => s.byId);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    wireMessageEvents();
    let alive = true;
    setLoading(true);
    useMessages
      .getState()
      .load({ agent: agentId }, limit)
      .then(() => alive && setError(null))
      .catch((err: unknown) => alive && setError(err))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [agentId, limit]);
  const messages = useMemo(() => selectMessages(byId, { agent: agentId }).slice(-limit), [byId, agentId, limit]);
  return { messages, loading, error };
}

export function AgentMessages({
  agentId,
  limit = 100,
  onReply,
}: {
  agentId: string;
  limit?: number;
  onReply?: (message: Message) => void;
}) {
  const { messages, loading, error } = useAgentMessages(agentId, limit);
  if (error) return <ErrorText error={error} />;
  if (loading && !messages.length) return <Spinner />;
  if (!messages.length) return <EmptyState>No messages yet.</EmptyState>;
  return (
    <ul className="ad-msg-list ad-msg-list--compact">
      {messages.map((m) => (
        <MessageItem key={m.id} message={m} perspective={agentId} onReply={onReply} />
      ))}
    </ul>
  );
}
