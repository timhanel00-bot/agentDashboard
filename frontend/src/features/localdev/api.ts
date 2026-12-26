/** Local development (WP-L): open agent work in a terminal, export branches into local checkouts. */
import { api, ApiError, unwrap } from '../../api/client';
import { confirmAction } from '../../ui';

const agent = (id: string) => ({ params: { path: { agent_id: id } } });
const repo = (id: string) => ({ params: { path: { repo_id: id } } });

export const localApi = {
  workspace: (agentId: string) => unwrap(api.GET('/api/agents/{agent_id}/workspace', agent(agentId))),
  openAgent: (agentId: string, path = '', force = false) =>
    unwrap(api.POST('/api/agents/{agent_id}/open-local-terminal', { ...agent(agentId), body: { path, force } })),
  openTerminal: (agentId: string) => unwrap(api.POST('/api/agents/{agent_id}/open-terminal', agent(agentId))),
  candidates: (repoId: string) => unwrap(api.GET('/api/repos/{repo_id}/local-candidates', repo(repoId))),
  exportBranch: (repoId: string, branch: string, opts: { name?: string; force?: boolean; open?: boolean } = {}) =>
    unwrap(api.POST('/api/repos/{repo_id}/export', { ...repo(repoId), body: { branch, ...opts } })),
  openRepo: (repoId: string) => unwrap(api.POST('/api/repos/{repo_id}/open-local-terminal', repo(repoId))),
};

/** Opens a terminal of this computer in the agent's workspace; asks before opening one whose git setup could run programs. */
export async function openLocalTerminal(agentId: string): Promise<void> {
  try {
    await localApi.openAgent(agentId);
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 409 || !e.message.includes('start a program')) throw e;
    const ok = await confirmAction({
      title: 'Open an untrusted workspace?',
      body: e.message,
      confirmLabel: 'Open anyway',
      danger: true,
    });
    if (ok) await localApi.openAgent(agentId, '', true);
  }
}
