/** Inspector tab "Shared": what the agent (or every member of the group) sees, by level. */
import { useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, EmptyState, ErrorText, Section, Spinner, Stack } from '../../ui';
import { LEVEL_LABEL, methodText, sharingApi, useSharing, wireSharingEvents, type EffectiveShare } from './api';

export function SharedTab({ node }: { node: GraphNode }) {
  const version = useSharing((s) => s.version);
  const nodes = useDashboard((s) => s.nodes);
  const openView = useDashboard((s) => s.openView);
  const [items, setItems] = useState<EffectiveShare[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => wireSharingEvents(), []);
  useEffect(() => {
    let live = true;
    sharingApi.effective(node.id).then(
      (e) => live && setItems(e),
      (e: unknown) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [node.id, nodes, version]);

  const level = node.kind === 'group' ? 'group' : 'task';
  return (
    <Stack gap={3}>
      <Section
        title={node.kind === 'group' ? 'Shared read-only with every member' : 'Shared read-only with this agent'}
        actions={
          <Button size="sm" variant="ghost" onClick={() => openView('share', { level, target: node.id })}>
            Share a host path read-only…
          </Button>
        }
      >
        <div className="sh-muted">The agents read these host files and folders but cannot change them.</div>
        <ErrorText error={error} />
        {items === null && !error && <Spinner />}
        {items?.length === 0 && <EmptyState>Nothing is shared read-only here. Drop a host path or a bundle on the card.</EmptyState>}
        <ul className="sh-list" data-testid="effective-shares">
          {items?.map((s) => (
            <li key={s.id} className="sh-row">
              <div>
                <strong>{s.name}</strong> <Badge tone={s.level === level && s.target === node.id ? 'accent' : 'neutral'}>
                  {s.level === 'shared' ? 'every project' : `${LEVEL_LABEL[s.level]} ${s.target_name}`}
                </Badge>{' '}
                <Badge>{s.mode}</Badge>
              </div>
              <div className="sh-muted sh-path">{s.agent_path || '(placed at the next start)'}</div>
              <div className="sh-muted">
                from <span className="sh-path">{s.source}</span> · {methodText(s)}
              </div>
            </li>
          ))}
        </ul>
        <Button size="sm" variant="ghost" onClick={() => openView('sharing', {})}>
          All shared files…
        </Button>
      </Section>
    </Stack>
  );
}
