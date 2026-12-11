/**
 * Local development (WP-L): "Open in CLion" (the agent's workspace, as it is now) and "Open in
 * Terminal" (a shell there, inside its container) on agents and, in the Repos view, export of
 * handed-in branches into the user's own checkout (`RepoList`).
 */
import { isAgent } from '../../api/types';
import { registerNodeAction } from '../../app/registry';
import { localApi, openAgentInIde } from './api';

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

registerNodeAction({
  id: 'open-terminal',
  label: 'Open in Terminal',
  order: 21,
  kinds: ['agent'],
  when: (n) => isAgent(n) && n.runtime === 'terok' && Boolean(n.runtime_ref),
  run: async (n) => {
    await localApi.openTerminal(n.id);
  },
});
