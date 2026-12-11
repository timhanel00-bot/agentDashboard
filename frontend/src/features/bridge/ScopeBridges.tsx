/**
 * The bridge settings of one scope: the same for the dashboard, a project, a group and a task.
 * Ticking a bridge offers it to every task in the scope; it opens nothing (PLAN.md 7.2).
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Checkbox, ErrorText, Spinner } from '../../ui';
import { AddBridge } from './AddBridge';
import { GatewaySetupButton, RegistryLink } from './GatewaySetup';
import { Grouped, UnitDot } from './Grouped';
import { OpenTasks } from './OpenTasks';
import { loadScope, setOffer, useBridge, type ScopeBridge, type ScopeRef } from './store';

export const refText = (ref: ScopeRef) => (ref.kind === 'dashboard' ? 'the dashboard' : `${ref.kind} ${ref.name}`);

/** Where the state of a line comes from, when it is not set at this scope. */
function originText(bridge: ScopeBridge, scope: string): string {
  if (!bridge.origin || bridge.origin.scope === scope) return '';
  return bridge.offered ? `from ${refText(bridge.origin)}` : `left out by ${refText(bridge.origin)}`;
}

/** The lines of one scope, loaded again whenever something about bridges changes. */
export function useScope(scope: string) {
  const revision = useBridge((s) => s.revision);
  const [bridges, setBridges] = useState<ScopeBridge[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let current = true;
    loadScope(scope).then(
      (data) => current && setBridges(data.bridges),
      (err: unknown) => current && setError(err),
    );
    return () => {
      current = false;
    };
  }, [scope, revision]);
  return { bridges, error };
}

export function ScopeBridges({ scope, kind }: { scope: string; kind: ScopeRef['kind'] }) {
  const targets = useBridge((s) => s.targets);
  const loadTargets = useBridge((s) => s.loadTargets);
  const loaded = useScope(scope);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    loadTargets().catch(setError);
  }, [loadTargets]);

  const toggle = useCallback(
    async (bridge: ScopeBridge, on: boolean) => {
      setBusy(true);
      setError(null);
      try {
        await setOffer(bridge.id, bridge.name, scope, on);
      } catch (e) {
        setError(e);
      } finally {
        setBusy(false);
      }
    },
    [scope],
  );

  const here = { dashboard: 'every task of every project', project: 'every task of this project', group: 'every task of this group', task: 'this task' }[kind];
  return (
    <div className="ad-bridge">
      <div className="ad-bridge__note">
        Ticked bridges are offered to {here}. That opens nothing: you open a bridge yourself for each task, from its Bridge menu,
        while it keeps running.
      </div>
      {targets && !targets.available && (
        <>
          <div className="ad-bridge__note">{targets.detail}</div>
          <GatewaySetupButton />
        </>
      )}
      {!loaded.bridges && !loaded.error && <Spinner />}
      {loaded.bridges?.length === 0 && targets?.available && <div className="ad-bridge__note">There are no bridges yet.</div>}
      {loaded.bridges && (
        <Grouped
          units={loaded.bridges}
          render={(bridge) => (
            <div className="ad-bridge__line">
              <div className="ad-bridge__target">
                <UnitDot id={bridge.id} />
                <Checkbox label={bridge.name} checked={bridge.offered} disabled={busy} onChange={(on) => void toggle(bridge, on)} />
                <span className="ad-bridge__note">{originText(bridge, scope)}</span>
              </div>
              <div className="ad-bridge__note ad-bridge__indent">
                {bridge.configured ? [bridge.host, bridge.image].filter(Boolean).join(' · ') : 'not set up in the gateway'}
              </div>
              {kind !== 'task' && (
                <div className="ad-bridge__indent">
                  <OpenTasks bridge={bridge.id} tasks={bridge.open} />
                </div>
              )}
            </div>
          )}
        />
      )}
      <ErrorText error={loaded.error ?? error} />
      {adding && targets ? (
        <AddBridge info={targets} scope={scope} onClose={() => setAdding(false)} />
      ) : (
        <div className="ad-bridge__target">
          {targets?.available && (
            <Button size="sm" disabled={busy} onClick={() => setAdding(true)}>
              New bridge
            </Button>
          )}
          <RegistryLink />
        </div>
      )}
    </div>
  );
}
