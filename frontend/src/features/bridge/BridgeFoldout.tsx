/** Node fold-out "Bridge": one checkbox per target, with the reason when it cannot work. */
import { useEffect, useState } from 'react';
import type { GraphNode } from '../../api/types';
import { Badge, Button, Checkbox, ErrorText, Spinner, TextInput, confirmAction } from '../../ui';
import { GatewaySetupButton, ManageTargets } from './GatewaySetup';
import {
  RECREATE_TEXT,
  SETUP_CONFIRM_TEXT,
  setProjectBridge,
  submitFactor,
  stateLabel,
  toggleTarget,
  toneOf,
  useBridge,
  type AgentBridge,
  type TargetState,
} from './store';

// Statuses in which ticking a target cannot do anything.
const BLOCKED = new Set(['not_installed', 'no_targets', 'not_terok', 'no_runtime']);

function confirmSetup(status: AgentBridge): Promise<boolean> {
  return confirmAction({
    title: status.project_bridge ? "Recreate this agent's container?" : 'Set up the bridge for this project?',
    body: status.project_bridge
      ? `The bridge is set up for this project, but this agent's container is older. ${RECREATE_TEXT}`
      : `${SETUP_CONFIRM_TEXT} ${RECREATE_TEXT}`,
    confirmLabel: status.project_bridge ? 'Recreate' : 'Set up the bridge',
  });
}

export function BridgeFoldout({ node }: { node: GraphNode }) {
  const status = useBridge((s) => s.byAgent[node.id]);
  const load = useBridge((s) => s.load);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState('');

  useEffect(() => {
    load(node.id).catch(setError);
  }, [node.id, load]);

  async function run(key: string, work: () => Promise<void>) {
    setBusy(key);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  }

  const toggle = (target: string, on: boolean) =>
    run(target, async () => {
      const result = await toggleTarget(node.id, target, on);
      if (result.needsSetup && status) {
        // A dashboard-made project without the bridge: one confirmation, then set up.
        if (await confirmSetup(status)) await toggleTarget(node.id, target, true, true);
      }
    });

  const sendFactor = (target: string, factor: string) =>
    run(`factor:${target}`, () => submitFactor(node.id, target, factor));

  const setUp = () =>
    run('setup', async () => {
      if (!status?.project_id || !(await confirmSetup(status))) return;
      const result = await setProjectBridge(status.project_id, true, node.id);
      setNote(result.detail);
    });

  if (!status) return error ? <ErrorText error={error} /> : <Spinner />;
  const offerSetup = status.status === 'not_provisioned' && status.can_set_up;
  return (
    <div className="ad-bridge" onPointerDown={(e) => e.stopPropagation()}>
      <Explanation status={status} />
      {status.status === 'not_installed' && <GatewaySetupButton onDone={() => load(node.id)} />}
      {offerSetup && (
        <Button size="sm" disabled={busy !== null} onClick={() => void setUp()}>
          {status.project_bridge ? "Recreate this agent's container" : 'Set up the bridge for this project'}
        </Button>
      )}
      {note && <div className="ad-bridge__note">{note}</div>}
      {status.targets.map((t) => (
        <div key={t.name}>
          <div className="ad-bridge__target">
            <Checkbox
              label={t.name}
              checked={t.wanted}
              disabled={BLOCKED.has(status.status) || busy !== null}
              onChange={(on) => void toggle(t.name, on)}
            />
            <Badge tone={toneOf(t.state)} title={`last reading: ${t.observed}`}>
              {stateLabel(t)}
            </Badge>
            {t.login && (
              <Badge tone="warning" title={t.prompt}>
                needs your login
              </Badge>
            )}
            {busy === t.name && <Spinner />}
          </div>
          {t.login && (
            <FactorForm target={t} busy={busy !== null} onSubmit={(factor) => sendFactor(t.name, factor)} />
          )}
          {t.error && <pre className="ad-bridge__hint">{t.error}</pre>}
        </div>
      ))}
      {status.status !== 'not_installed' && status.status !== 'not_terok' && <ManageTargets onDone={() => load(node.id)} />}
      <ErrorText error={error} />
      {status.status === 'ok' && <div className="ad-bridge__note">{status.restart_note}</div>}
      <Button size="sm" variant="ghost" onClick={() => load(node.id).catch(setError)}>
        Refresh
      </Button>
    </div>
  );
}

/** The second factor (one-time code) for a target's login; sent once, never kept. */
function FactorForm({
  target,
  busy,
  onSubmit,
}: {
  target: TargetState;
  busy: boolean;
  onSubmit: (factor: string) => Promise<void>;
}) {
  const [factor, setFactor] = useState('');
  return (
    <form
      className="ad-bridge__factor"
      onSubmit={(e) => {
        e.preventDefault();
        if (!factor) return;
        void onSubmit(factor).finally(() => setFactor(''));
      }}
    >
      <TextInput
        type="password"
        autoComplete="one-time-code"
        aria-label={`Second factor for ${target.name}`}
        placeholder={target.prompt || 'one-time code'}
        value={factor}
        disabled={busy}
        onChange={(e) => setFactor(e.target.value)}
      />
      <Button size="sm" type="submit" disabled={busy || !factor}>
        Log in
      </Button>
    </form>
  );
}

function Explanation({ status }: { status: AgentBridge }) {
  if (status.status === 'ok' && !status.detail) return null;
  return (
    <div className={`ad-bridge__explain${status.status === 'ok' ? '' : ' ad-bridge__explain--warn'}`}>
      <div>{status.detail}</div>
      {status.hint && <pre className="ad-bridge__hint">{status.hint}</pre>}
    </div>
  );
}
