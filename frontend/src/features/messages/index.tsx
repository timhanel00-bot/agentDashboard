/** Messages feature (WP-C): the network message log view, a node action and an inspector tab. */
import type { GraphNode } from '../../api/types';
import { registerInspectorTab, registerNodeAction, registerView } from '../../app/registry';
import { AgentMessages } from './AgentMessages';
import { MessagesView } from './MessagesView';
import { wireMessageEvents } from './store';
import './messages.css';

export { AgentMessages, useAgentMessages } from './AgentMessages';

wireMessageEvents();

registerView({ id: 'messages', title: 'Messages', placement: 'drawer', order: 30, component: MessagesView });

registerNodeAction({
  id: 'show-messages',
  label: 'Show messages',
  order: 30,
  kinds: ['agent'],
  run: (node, ctx) => ctx.openView('messages', { agent: node.id }),
});

registerInspectorTab({
  id: 'messages',
  title: 'Messages',
  order: 40,
  kinds: ['agent'],
  component: ({ node }: { node: GraphNode }) => <AgentMessages agentId={node.id} />,
});
