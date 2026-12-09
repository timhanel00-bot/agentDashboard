/**
 * Local development (WP-L): "Open in CLion" on agents (the agent's workspace, as it is now) and,
 * in the Repos view, export of handed-in branches into the user's own checkout (`RepoList`).
 */
import { isAgent } from '../../api/types';
import { registerNodeAction } from '../../app/registry';
import { openAgentInIde } from './api';

registerNodeAction({
  id: 'open-ide',
  label: 'Open in CLion',
  order: 20,
  kinds: ['agent'],
  when: (n) => isAgent(n) && Boolean(n.runtime_ref),
  run: async (n) => {
    await openAgentInIde(n.id);
  },
});
