/** Node fold-out "Bridge": opens and closes the bridges offered to a task, or says why it cannot. */
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, Checkbox, ErrorText, Spinner, TextInput, confirmAction } from '../../ui';
import { PendingBridgeRequests } from './BridgeRequests';
import { GatewaySetupButton } from './GatewaySetup';
import { Grouped, UnitDot } from './Grouped';
import {
  RECREATE_TEXT,
  SETUP_CONFIRM_TEXT,
  openBridgeTerminal,
  setProjectBridge,
  submitFactor,
  stateLabel,
  toggleTarget,
  toneOf,
  useBridge,
  type AgentBridge,
  type TargetState,
} from './store';

// Statuses in which opening a bridge cannot do anything.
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

/** `inSettings`: shown below the offers of the same task, so the way there is left out. */
export function BridgeFoldout({ node, inSettings = false }: { node: GraphNode; inSettings?: boolean }) {
  const revision = useBridge((s) => s.revision);
  const status = useBridge((s) => s.byAgent[node.id]);
  const load = useBridge((s) => s.load);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState('');

  useEffect(() => {
    load(node.id).catch(setError);
  }, [node.id, load, revision]);

  async function run(key: string, work: () => Promise<void>): Promise<boolean> {
    setBusy(key);
    setError(null);
    try {
      await work();
      return true;
    } catch (e) {
      setError(e);
      return false;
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

  const sendFactor = async (target: string, factor: string) =>
    void (await run(`factor:${target}`, () => submitFactor(node.id, target, factor)));

  const setUp = () =>
    run('setup', async () => {
      if (!status?.project_id || !(await confirmSetup(status))) return;
      const result = await setProjectBridge(status.project_id, true, node.id);
      setNote(result.detail);
    });

  const restart = () =>
    run('restart', async () => {
      await unwrap(api.POST('/api/agents/{agent_id}/restart', { params: { path: { agent_id: node.id } } }));
      await load(node.id);
    });

  const waiting = (status?.targets ?? []).filter((t) => t.needs_restart).map((t) => t.label || t.name);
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
      <PendingBridgeRequests agentId={node.id} />
      <Grouped
        units={status.targets.map((t) => ({ ...t, id: t.name, name: t.label || t.name }))}
        render={(t) => (
          <div>
            <div className="ad-bridge__target">
              <UnitDot id={t.id} />
              <Checkbox
                label={t.name}
                checked={t.wanted}
                disabled={BLOCKED.has(status.status) || busy !== null}
                onChange={(on) => void toggle(t.id, on)}
              />
              <Badge tone={toneOf(t.state)} title={`last reading: ${t.observed}`}>
                {stateLabel(t)}
              </Badge>
              {t.by_mandate && (
                <Badge title="This agent manages the machine's bridges: access to look after it, opened by the dashboard">looks after it</Badge>
              )}
              {t.login && (
                <Badge tone="warning" title={t.prompt}>
                  needs your login
                </Badge>
              )}
              {t.state === 'Open' && (
                <Button
                  size="sm"
                  variant="ghost"
                  title="A shell in the bridge's container, on this computer"
                  disabled={busy !== null}
                  onClick={() => void run(`terminal:${t.id}`, () => openBridgeTerminal(t.id))}
                >
                  Open in Terminal
                </Button>
              )}
              {busy === t.id && <Spinner />}
            </div>
            {t.login && (
              <FactorForm target={{ ...t, name: t.id }} busy={busy !== null} onSubmit={(factor) => sendFactor(t.id, factor)} />
            )}
            {t.error && <pre className="ad-bridge__hint">{t.error}</pre>}
          </div>
        )}
      />
      {waiting.length > 0 && (
        <div className="ad-bridge__note">
          {waiting.join(', ')}: offered after this session started, so the agent does not see {waiting.length > 1 ? 'them' : 'it'} yet.{' '}
          <Button size="sm" disabled={busy !== null} onClick={() => void restart()}>
            Restart the agent
          </Button>
        </div>
      )}
      {status.status === 'no_targets' && !inSettings && (
        <Button size="sm" variant="ghost" onClick={() => useDashboard.getState().focusSettings(node.id)}>
          Choose bridges for this task
        </Button>
      )}
      <ErrorText error={error} />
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
  const submit = () => {
    if (factor && !busy) void onSubmit(factor).finally(() => setFactor(''));
  };
  // Not a <form>: this also stands inside the agent settings form.
  return (
    <div className="ad-bridge__factor">
      <TextInput
        type="password"
        autoComplete="one-time-code"
        aria-label={`Second factor for ${target.name}`}
        placeholder={target.prompt || 'one-time code'}
        value={factor}
        disabled={busy}
        onChange={(e) => setFactor(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter') return;
          e.preventDefault();
          submit();
        }}
      />
      <Button size="sm" disabled={busy || !factor} onClick={submit}>
        Log in
      </Button>
    </div>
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
