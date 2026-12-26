/**
 * Local development (WP-L): a terminal in an agent's workspace, inside its container or on this
 * computer, and, in the Repos view, export of handed-in branches into the user's own checkout
 * (`RepoList`).
 */
import { isAgent } from '../../api/types';
import { registerNodeAction } from '../../app/registry';
import { localApi, openLocalTerminal } from './api';

registerNodeAction({
  id: 'open-terminal',
  label: 'Open in Terminal (inside container)',
  order: 20,
  kinds: ['agent'],
  when: (n) => isAgent(n) && n.runtime === 'terok' && Boolean(n.runtime_ref),
  run: async (n) => {
    await localApi.openTerminal(n.id);
  },
});

registerNodeAction({
  id: 'open-local-terminal',
  label: 'Open in Terminal (local)',
  order: 21,
  kinds: ['agent'],
  when: (n) => isAgent(n) && Boolean(n.runtime_ref),
  run: async (n) => {
    await openLocalTerminal(n.id);
  },
});
