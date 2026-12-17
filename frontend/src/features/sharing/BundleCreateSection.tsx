/** Create-dialog section: file bundles the new agent gets at task level (PLAN.md 11.7). */
import { useEffect } from 'react';
import type { AgentDraft } from '../../app/registry';
import { Checkbox } from '../../ui';
import { useSharing, wireSharingEvents } from './api';

export function BundleCreateSection({ draft, update }: { draft: AgentDraft; update: (patch: Partial<AgentDraft>) => void }) {
  const bundles = useSharing((s) => s.bundles);
  const loaded = useSharing((s) => s.loaded);
  useEffect(() => {
    wireSharingEvents();
    if (!loaded) void useSharing.getState().load();
  }, [loaded]);
  const chosen = draft.bundles ?? [];
  if (!bundles.length) {
    return <div className="sh-muted">No read-only bundles yet; create them in the Read-only shares view.</div>;
  }
  return (
    <div className="sh-bundle-ticks">
      {bundles.map((b) => (
        <Checkbox
          key={b.id}
          label={`${b.name} (${b.entries.length} path${b.entries.length === 1 ? '' : 's'})`}
          checked={chosen.includes(b.id)}
          onChange={(on) => update({ bundles: on ? [...chosen, b.id] : chosen.filter((x) => x !== b.id) })}
        />
      ))}
      <div className="sh-muted">Shared read-only with this agent only: it can read them on the host but not change them. A preset may name bundles too.</div>
    </div>
  );
}
