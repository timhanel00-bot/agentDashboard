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
