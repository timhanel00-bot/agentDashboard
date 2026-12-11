/** The Compute view's List: every unit by machine, with its scopes, what is left out of them, and where it is open. */
import { useEffect, useState } from 'react';
import { EditableName } from '../../app/EditableName';
import { Badge, Button, Checkbox, EmptyState, ErrorText, Section, Spinner, Stack, confirmAction } from '../../ui';
import { AddBridge } from './AddBridge';
import { GatewaySetupButton } from './GatewaySetup';
import { Grouped, UnitDot } from './Grouped';
import { OpenTasks } from './OpenTasks';
import {
  loadBridges,
  loadScopeTree,
  openBridgeTerminal,
  removeBridge,
  renameBridge,
  setOffer,
  useBridge,
  type Bridge,
  type ScopeRef,
  type ScopeState,
} from './store';

const ROUTES: Record<string, { label: string; tone: 'success' | 'warning' | 'neutral' }> = {
  connected: { label: 'connected', tone: 'success' },
  connecting: { label: 'connecting', tone: 'neutral' },
  failed: { label: 'failed', tone: 'warning' },
  disconnected: { label: 'not connected', tone: 'neutral' },
};

const placeText = (ref: ScopeRef) =>
  ref.kind === 'dashboard'
    ? 'Dashboard (all projects)'
    : ref.kind === 'project'
      ? `Project ${ref.name}`
      : `${ref.kind === 'group' ? 'Group' : 'Task'} ${ref.name} (${ref.project})`;

export function BridgesView() {
  const revision = useBridge((s) => s.revision);
  const targets = useBridge((s) => s.targets);
  const loadTargets = useBridge((s) => s.loadTargets);
  const [bridges, setBridges] = useState<Bridge[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    loadTargets().catch(setError);
    loadBridges().then(setBridges, setError);
  }, [loadTargets, revision]);

  return (
    <Stack>
      <Section title="Compute bridges">
        <div className="ad-bridge">
          <div className="ad-bridge__note">
            A bridge connects tasks to a container on another machine, through the computeMCP gateway on this computer. It is offered
            to the tasks in its scopes; you open it for each task yourself.
          </div>
          {targets && !targets.available && (
            <>
              <div className="ad-bridge__note">{targets.detail}</div>
              <GatewaySetupButton />
            </>
          )}
          {targets?.available &&
            (adding ? (
              <AddBridge info={targets} onClose={() => setAdding(false)} />
            ) : (
              <Button size="sm" onClick={() => setAdding(true)}>
                New bridge
              </Button>
            ))}
          <ErrorText error={error} />
        </div>
      </Section>
      {!bridges && !error && <Spinner />}
      {bridges?.length === 0 && targets?.available && <EmptyState>There are no bridges yet.</EmptyState>}
      {bridges && <Grouped units={bridges} render={(b) => <BridgeCard bridge={b} />} />}
    </Stack>
  );
}

function BridgeCard({ bridge }: { bridge: Bridge }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [tree, setTree] = useState(false);
  const route = ROUTES[bridge.route];

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    const ok = await confirmAction({
      title: `Remove ${bridge.name}?`,
      body: bridge.configured
        ? 'It closes for every task in every project, and commands running there through computeMCP are cut off. ' +
          'The container and its files on that host stay.'
        : 'The gateway does not know this bridge. Its scopes are forgotten.',
      confirmLabel: 'Remove bridge',
      danger: true,
    });
    if (ok) await run(() => removeBridge(bridge.id));
  }

  return (
    <Section>
      <div className="ad-bridge" data-testid={`bridge-${bridge.id}`}>
        <div className="ad-bridge__target">
          <UnitDot id={bridge.id} />
          <strong className="ad-bridge__name">
            <EditableName key={bridge.name} singleClick name={bridge.name} onSave={(name) => renameBridge(bridge.id, name)} />
          </strong>
          {route && <Badge tone={route.tone}>{route.label}</Badge>}
          {!bridge.configured && <Badge tone="warning">not set up in the gateway</Badge>}
          {bridge.parent && <span className="ad-bridge__note">environment of {bridge.parent}</span>}
        </div>
        {bridge.configured && (
          <div className="ad-bridge__note">
            {bridge.host}
            {bridge.image && ` · image ${bridge.image}`}
            {bridge.gpus.length > 0 && ` · GPU access: ${bridge.gpus.join(', ')}`}
          </div>
        )}
        {bridge.error && <pre className="ad-bridge__hint">{bridge.error}</pre>}
        {bridge.offers.length ? (
          <ul className="ad-bridge__scopes" aria-label={`Scopes of ${bridge.name}`}>
            {bridge.offers.map((offer) => (
              <li key={offer.scope.scope}>
                {placeText(offer.scope)}
                {offer.excluded.length > 0 && (
                  <ul>
                    {offer.excluded.map((e) => (
                      <li key={e.scope} className="ad-bridge__note">
                        excluded: {placeText(e)}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <div className="ad-bridge__note">Offered nowhere yet.</div>
        )}
        <OpenTasks bridge={bridge.id} tasks={bridge.open} />
        <details onToggle={(e) => setTree(e.currentTarget.open)}>
          <summary className="ad-bridge__note">Change scopes</summary>
          {tree && <ScopeTree bridge={bridge} busy={busy} run={run} />}
        </details>
        <div className="ad-bridge__target">
          {bridge.configured && (
            <Button
              size="sm"
              title={
                bridge.route === 'connected'
                  ? "A shell in the bridge's container, on this computer"
                  : 'The bridge is not connected. It connects when you open it for a task.'
              }
              disabled={busy || bridge.route !== 'connected'}
              onClick={() => void run(() => openBridgeTerminal(bridge.id))}
            >
              Open in Terminal
            </Button>
          )}
          <Button size="sm" variant="ghost" disabled={busy} aria-label={`Remove ${bridge.name}`} onClick={() => void remove()}>
            Remove
          </Button>
          {busy && <Spinner />}
        </div>
        <ErrorText error={error} />
      </div>
    </Section>
  );
}

/** Every scope there is, ticked where the bridge is offered. */
export function ScopeTree({ bridge, busy, run }: { bridge: Bridge; busy: boolean; run: (work: () => Promise<unknown>) => Promise<void> }) {
  const revision = useBridge((s) => s.revision);
  const [lines, setLines] = useState<ScopeState[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    loadScopeTree(bridge.id).then(setLines, setError);
  }, [bridge.id, revision]);
  if (!lines) return error ? <ErrorText error={error} /> : <Spinner />;
  return (
    <div role="group" aria-label={`Change scopes of ${bridge.name}`}>
      {lines.map(({ scope, level, offered }) => (
        <div key={scope.scope} style={{ paddingLeft: `calc(${level} * var(--space-4))` }}>
          <Checkbox
            label={
              <>
                {scope.name} <span className="ad-bridge__note">{scope.kind === 'dashboard' ? 'all projects' : scope.kind}</span>
              </>
            }
            checked={offered}
            disabled={busy}
            onChange={(on) => void run(() => setOffer(bridge.id, bridge.name, scope.scope, on))}
          />
        </div>
      ))}
    </div>
  );
}
