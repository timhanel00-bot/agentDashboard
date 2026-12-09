/**
 * Start an agent, first asking the user to confirm runtime setup steps (PLAN.md 7.1: for terok,
 * adding the read-only shared folder mount to the project's run.podman_args, with a second
 * confirmation for projects the dashboard did not create). Throws the server's refusal.
 */
import { api, unwrap } from '../api/client';
import { confirmAction } from '../ui';

function agentPath(id: string) {
  return { params: { path: { agent_id: id } } };
}

export async function startAgent(id: string): Promise<boolean> {
  const steps = await unwrap(api.GET('/api/agents/{agent_id}/runtime-setup', agentPath(id)));
  if (steps.length) {
    const confirm: string[] = [];
    for (const step of steps) {
      const ok = await confirmAction({ title: 'Change the runtime configuration?', body: step.text, confirmLabel: 'Change it' });
      if (!ok) return false;
      confirm.push(step.id);
      if (step.second_confirmation) {
        const again = await confirmAction({
          title: 'Confirm a second time',
          body: 'This project was not created by the dashboard. Change its configuration anyway?',
          confirmLabel: 'Yes, change it',
        });
        if (!again) return false;
        confirm.push(step.second_confirmation);
      }
    }
    await unwrap(api.POST('/api/agents/{agent_id}/runtime-setup', { ...agentPath(id), body: { confirm } }));
  }
  await unwrap(api.POST('/api/agents/{agent_id}/start', agentPath(id)));
  return true;
}
