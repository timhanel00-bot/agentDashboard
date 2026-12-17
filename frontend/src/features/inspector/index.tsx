/**
 * Inspector (WP-A): the "Settings" tab of agents, the "Group" tab of groups, and lifecycle node
 * actions (restart added; delete replaced by one that confirms in the app dialog).
 */
import { api, unwrap } from '../../api/client';
import { isAgent } from '../../api/types';
import { usePresetFromNode } from '../presets/fromNode';
import { registerCreateAgentSection, registerInspectorTab, registerNodeAction } from '../../app/registry';
import { deleteNodeConfirmed } from '../canvas/actions';
import { AgentSettings } from './AgentSettings';
import { CreateCapabilities } from './CreateCapabilities';
import { GroupSettings } from './GroupSettings';
import './inspector.css';

const LIVE = new Set(['starting', 'idle', 'working', 'waiting', 'blocked']);

registerInspectorTab({ id: 'settings', title: 'Settings', order: 10, kinds: ['agent'], component: AgentSettings });
registerCreateAgentSection({ id: 'capabilities', title: 'Capabilities', order: 10, presets: true, component: CreateCapabilities });
registerInspectorTab({ id: 'group', title: 'Group', order: 10, kinds: ['group'], component: GroupSettings });

registerNodeAction({
  id: 'restart',
  label: 'Restart',
  order: 12,
  kinds: ['agent'],
  when: (n) => isAgent(n) && LIVE.has(n.state),
  run: async (n) => {
    await unwrap(api.POST('/api/agents/{agent_id}/restart', { params: { path: { agent_id: n.id } } }));
  },
});

registerNodeAction({
  id: 'save-as-preset',
  label: 'Save as preset…',
  order: 40,
  kinds: ['agent'],
  run: (n) => {
    usePresetFromNode.getState().open(n.id);
  },
});

registerNodeAction({
  id: 'delete',
  label: 'Delete',
  order: 1000,
  kinds: ['agent', 'group'],
  danger: true,
  run: async (n) => {
    await deleteNodeConfirmed(n);
  },
});
