/** Create-dialog section: the bridge targets to open once the new agent's task runs. */
import { useEffect, useState } from 'react';
import type { AgentDraft } from '../../app/registry';
import { useDashboard } from '../../app/store';
import { Checkbox, ErrorText, Spinner, confirmAction } from '../../ui';
import { GatewaySetupButton, ManageLink } from './GatewaySetup';
import { SETUP_CONFIRM_TEXT, setProjectBridge, useBridge } from './store';

export function BridgeCreateSection({
  draft,
  update,
}: {
  draft: AgentDraft;
  update: (patch: Partial<AgentDraft>) => void;
}) {
  const targets = useBridge((s) => s.targets);
  const loadTargets = useBridge((s) => s.loadTargets);
  const runtimes = useDashboard((s) => s.runtimes);
  const project = useDashboard((s) => s.projects.find((p) => p.id === (draft.project ?? s.projectId)));
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    loadTargets().catch(setError);
  }, [loadTargets]);

  // The targets the project (or the dashboard) sets for new agents start ticked.
  useEffect(() => {
    if (draft.bridge_targets == null && project) update({ bridge_targets: [...project.effective_settings.bridge_targets] });
  }, [draft.bridge_targets, project, update]);

  const runtime = draft.runtime ?? project?.effective_runtime ?? runtimes.find((r) => r.default)?.name ?? null;
  const chosen = draft.bridge_targets ?? [];
  if (error) return <ErrorText error={error} />;
  if (!targets) return <Spinner />;
  if (!targets.available || !targets.targets.length) {
    return (
      <div className="ad-bridge">
        <div className="ad-bridge__note">{targets.detail || 'No bridge targets are configured.'}</div>
        {targets.available ? <ManageLink /> : <GatewaySetupButton />}
      </div>
    );
  }
  const terok = runtime === 'terok';
  const binding = project?.runtime_binding;
  const canSetUp = terok && binding != null && binding.mode !== 'adopted';

  const tick = async (name: string, on: boolean) => {
    setError(null);
    if (on && canSetUp && project && !binding?.bridge) {
      // A dashboard-made project without the bridge mounts: set it up once, then tick.
      const ok = await confirmAction({
        title: 'Set up the bridge for this project?',
        body: `${SETUP_CONFIRM_TEXT} The new agent's container is created with the mounts.`,
        confirmLabel: 'Set up the bridge',
      });
      if (!ok) return;
      try {
        await setProjectBridge(project.id, true);
      } catch (e) {
        setError(e);
        return;
      }
    }
    update({ bridge_targets: on ? [...chosen, name].sort() : chosen.filter((t) => t !== name) });
  };

  return (
    <div className="ad-bridge">
      {targets.targets.map((name) => (
        <Checkbox
          key={name}
          label={name}
          checked={chosen.includes(name)}
          disabled={!terok}
          onChange={(on) => void tick(name, on)}
        />
      ))}
      <div className="ad-bridge__note">
        {!terok
          ? 'The bridge applies to terok agents only.'
          : binding?.mode === 'adopted' && !binding.bridge
            ? 'Ticked targets open once the task runs. This adopted terok project needs the computeMCP client mount and Shield grant added by hand (the Bridge fold-out shows how).'
            : 'Ticked targets open once the task runs; the agent gets one MCP server per target. When a target needs your second factor, the agent is flagged and its Bridge fold-out asks for it.'}
      </div>
    </div>
  );
}
