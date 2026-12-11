/** Create-dialog section: the bridges offered to the new task. None of them is opened. */
import type { AgentDraft } from '../../app/registry';
import { useDashboard } from '../../app/store';
import { Checkbox, ErrorText, Spinner } from '../../ui';
import { RegistryLink } from './GatewaySetup';
import { Grouped, UnitDot } from './Grouped';
import { refText, useScope } from './ScopeBridges';

export function BridgeCreateSection({
  draft,
  update,
}: {
  draft: AgentDraft;
  update: (patch: Partial<AgentDraft>) => void;
}) {
  const runtimes = useDashboard((s) => s.runtimes);
  const project = useDashboard((s) => s.projects.find((p) => p.id === (draft.project ?? s.projectId)));
  const scope = draft.parent ? `node:${draft.parent}` : project ? `project:${project.id}` : 'dashboard';
  const { bridges, error } = useScope(scope);

  const runtime = draft.runtime ?? project?.effective_runtime ?? runtimes.find((r) => r.default)?.name ?? null;
  if (error) return <ErrorText error={error} />;
  if (!bridges) return <Spinner />;
  if (!bridges.length) {
    return (
      <div className="ad-bridge">
        <div className="ad-bridge__note">There are no bridges yet.</div>
        <RegistryLink />
      </div>
    );
  }
  const terok = runtime === 'terok';
  // Null: the task follows its scopes, also when they change later.
  const chosen = draft.bridges ?? bridges.filter((b) => b.offered).map((b) => b.id);
  return (
    <div className="ad-bridge">
      <Grouped
        units={bridges}
        render={(b) => (
          <div className="ad-bridge__target">
            <UnitDot id={b.id} />
            <Checkbox
              label={b.name}
              checked={terok && chosen.includes(b.id)}
              disabled={!terok}
              onChange={(on) => update({ bridges: on ? [...chosen, b.id] : chosen.filter((id) => id !== b.id) })}
            />
            {b.offered && b.origin && <span className="ad-bridge__note">from {refText(b.origin)}</span>}
          </div>
        )}
      />
      <div className="ad-bridge__note">
        {terok
          ? 'Ticked bridges are offered to the task. None is opened: you do that from its Bridge menu, while it runs.'
          : 'Bridges work for terok agents only.'}
      </div>
    </div>
  );
}
