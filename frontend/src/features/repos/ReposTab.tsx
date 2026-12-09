/** Inspector tab "Repos" on agents with `repos.manage`: the repos of their level and the levels above. */
import { useEffect } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Button, ErrorText, Spinner, Stack } from '../../ui';
import { levelsOf, useRepos, wireReposEvents } from './api';
import { RepoList } from './RepoList';

export const canManageRepos = (node: GraphNode) =>
  node.kind === 'agent' && node.capabilities.includes('repos.manage');

export function ReposTab({ node }: { node: GraphNode }) {
  const nodes = useDashboard((s) => s.nodes);
  const openView = useDashboard((s) => s.openView);
  const loaded = useRepos((s) => s.loaded);
  const error = useRepos((s) => s.error);
  useEffect(() => {
    wireReposEvents();
    void useRepos.getState().load();
  }, []);
  return (
    <Stack gap={3}>
      <ErrorText error={error} />
      {!loaded && <Spinner />}
      <RepoList levels={levelsOf(node, nodes)} />
      <div>
        <Button size="sm" variant="ghost" onClick={() => openView('repos', {})}>
          All repositories and publish requests…
        </Button>
      </div>
    </Stack>
  );
}
