/** Node fold-out "Bridge": one checkbox per target, with the reason when it cannot work. */
import { useEffect, useState } from 'react';
import { isAgent, type GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button, Checkbox, ErrorText, Spinner, TextInput, confirmAction } from '../../ui';
import { GatewaySetupButton, ManageLink } from './GatewaySetup';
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

  // What the project sets for new agents; this agent follows it only when the user says so here.
  const defaults = useDashboard(
    (s) => s.projects.find((p) => p.id === (isAgent(node) ? node.project : null))?.effective_settings.bridge_targets,
  );
  const wanted = (status?.targets ?? []).filter((t) => t.wanted).map((t) => t.name).sort();

  async function matchProject() {
    const open = (defaults ?? []).filter((t) => !wanted.includes(t));
    const close = wanted.filter((t) => !defaults?.includes(t));
    const ok = await confirmAction({
      title: `Use the project's compute targets for ${node.name}?`,
      body: [
        open.length ? `Opens ${open.join(', ')}.` : '',
        close.length ? `Closes ${close.join(', ')}: this agent's sessions and jobs there end.` : '',
        'Later changes of the project setting do not change this agent.',
      ].filter(Boolean).join(' '),
      confirmLabel: 'Change this agent',
    });
    if (!ok) return;
    for (const target of close) if (!(await toggle(target, false))) return;
    for (const target of open) if (!(await toggle(target, true))) return;
  }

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
      {defaults && !BLOCKED.has(status.status) && String(defaults) !== String(wanted) && (
        <div className="ad-bridge__note">
          This agent has its own setting. New agents of this project start with: {defaults.join(', ') || 'no targets'}.{' '}
          <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void matchProject()}>
            Use the project's setting
          </Button>
        </div>
      )}
      {status.status === 'no_targets' && <ManageLink />}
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
