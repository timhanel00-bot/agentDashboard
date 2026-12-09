/** Built-in registrations of the shell: lifecycle node actions and the "Create" palette section. */
import { startAgent } from './startAgent';
import { api, unwrap } from '../api/client';
import { isAgent } from '../api/types';
import { Button, Stack } from '../ui';
import { ProjectSettings } from './ProjectSettings';
import { registerNodeAction, registerPaletteSection, registerView } from './registry';
import { useDashboard } from './store';

const LIVE = new Set(['starting', 'idle', 'working', 'waiting', 'blocked']);

function agentPath(id: string) {
  return { params: { path: { agent_id: id } } };
}

registerNodeAction({
  id: 'start',
  label: 'Start',
  order: 10,
  kinds: ['agent'],
  when: (n) => isAgent(n) && !LIVE.has(n.state),
  run: async (n) => {
    await startAgent(n.id);
  },
});

registerNodeAction({
  id: 'stop',
  label: 'Stop',
  order: 11,
  kinds: ['agent'],
  when: (n) => isAgent(n) && LIVE.has(n.state),
  run: async (n) => {
    await unwrap(api.POST('/api/agents/{agent_id}/stop', agentPath(n.id)));
  },
});

registerNodeAction({
  id: 'delete',
  label: 'Delete',
  order: 1000,
  kinds: ['agent', 'group'],
  danger: true,
  run: async (n, ctx) => {
    const what = n.kind === 'group' ? 'this group and everything inside it' : 'this agent';
    if (!window.confirm(`Delete ${what}?`)) return;
    await unwrap(api.DELETE('/api/nodes/{node_id}', { params: { path: { node_id: n.id } } }));
    ctx.select(null);
  },
});

function CreatePalette() {
  const openCreateAgent = useDashboard((s) => s.openCreateAgent);
  const createGroup = async () => {
    const project = useDashboard.getState().projectId;
    const node = await unwrap(api.POST('/api/nodes', { body: { kind: 'group', name: 'Group', project } }));
    useDashboard.getState().select(node.id);
  };
  return (
    <Stack gap={2}>
      <Button variant="primary" onClick={() => openCreateAgent()}>
        New agent
      </Button>
      <Button onClick={createGroup}>New group</Button>
    </Stack>
  );
}

registerPaletteSection({ id: 'create', title: 'Create', order: 0, component: CreatePalette });

registerView({
  id: 'project-settings',
  title: 'Project settings',
  placement: 'drawer',
  nav: false,
  component: ProjectSettings,
});
