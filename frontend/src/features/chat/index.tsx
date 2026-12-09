/** Chat feature (WP-F): the `chat` view, the `open-chat` node action and an inspector tab. */
import { MessageSquare } from 'lucide-react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { registerInspectorTab, registerNodeAction, registerView } from '../../app/registry';
import { Button, EmptyState } from '../../ui';
import { ChatPanel } from './ChatPanel';
import { wireChatEvents } from './store';

wireChatEvents();

function InspectorChat({ node }: { node: GraphNode }) {
  return (
    <div className="ad-chat-inspector">
      <Button size="sm" onClick={() => useDashboard.getState().openView('chat', { agent: node.id })}>
        <MessageSquare size={14} /> Open full chat
      </Button>
      <ChatPanel agentId={node.id} compact />
    </div>
  );
}

registerInspectorTab({ id: 'chat', title: 'Chat', order: 0, kinds: ['agent'], component: InspectorChat });

registerView({
  id: 'chat',
  title: 'Chat',
  placement: 'fullscreen',
  nav: false,
  component: ({ params }) =>
    params.agent ? <ChatPanel agentId={params.agent} /> : <EmptyState>No agent selected.</EmptyState>,
});

registerNodeAction({
  id: 'open-chat',
  label: 'Open chat',
  order: 20,
  kinds: ['agent'],
  run: (node, ctx) => ctx.openView('chat', { agent: node.id }),
});
