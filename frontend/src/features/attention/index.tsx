import { registerView } from '../../app/registry';
import { onEvent } from '../../app/store';
import { AttentionBadge, AttentionView } from './AttentionView';
import { useAttention } from './store';

registerView({
  id: 'attention',
  title: 'Attention',
  order: 5,
  placement: 'drawer',
  badge: AttentionBadge,
  component: AttentionView,
});

onEvent('attention', (event) => useAttention.getState().apply(event));

// Keep the agents of other projects current that items name.
onEvent('node', (event) => {
  const node = event.data as { id?: string } | null;
  if (event.type !== 'node.deleted' && node?.id && node.id in useAttention.getState().agents) void useAttention.getState().loadAgent(node.id);
});
