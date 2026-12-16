/**
 * Agents that manage the bridges of a machine (PLAN.md 7.2): the user's one approval per agent
 * and machine, what was done under it, and "Revoke". Shown on the machine and on the agent's task.
 */
import { UserCog } from 'lucide-react';
import { useState } from 'react';
import type { Schemas } from '../../api/types';
import { api, unwrap } from '../../api/client';
import { Badge, Button, ErrorText, confirmAction } from '../../ui';
import type { Model } from './derive';
import { useCompute } from './store';

export type Mandate = Schemas['BridgeMandate'];
type Action = Mandate['actions'][number];

const FEW = 4;

const when = (iso: string) => new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

export const managersOf = (m: Model, machine: string): Mandate[] =>
  m.topology.mandates.filter((x) => x.machine === machine && x.state === 'active');

/** One line of the activity: "Opened HAL for T", with the reason in the agent's words. */
export function actionText(a: Action): string {
  const unit = a.unit_name || a.unit;
  if (a.own)
    return a.action === 'open' ? `${a.error ? 'Could not open' : 'Opened'} ${unit} for itself` : `Closed its own access to ${unit}`;
  if (a.error) return `Could not open ${unit} for ${a.agent_name}`;
  if (a.action === 'decline') return `Declined ${unit} for ${a.agent_name}`;
  const done = a.action === 'open' ? 'Opened' : a.forced ? 'Closed, ending running work,' : 'Closed';
  return `${done} ${unit} for ${a.agent_name}`;
}

function Activity({ actions }: { actions: Action[] }) {
  const [all, setAll] = useState(false);
  if (!actions.length) return <div className="cx-sheet__note">Nothing done yet.</div>;
  const shown = all ? actions : actions.slice(0, FEW);
  return (
    <>
      <ol className="cx-mandate__log" aria-label="Activity">
        {shown.map((a, i) => (
          <li key={`${a.at}-${i}`} className={a.error ? 'cx-mandate__failed' : undefined}>
            <time dateTime={a.at}>{when(a.at)}</time>
            <span>
              {actionText(a)}
              {(a.error || (a.reason && !a.own)) && <span className="cx-mandate__why">{a.error || a.reason}</span>}
            </span>
          </li>
        ))}
      </ol>
      {actions.length > FEW && (
        <button type="button" className="cx-link" onClick={() => setAll(!all)}>
          {all ? 'Show less' : `Show ${actions.length - FEW} more`}
        </button>
      )}
    </>
  );
}

function Card({ mandate, on, m }: { mandate: Mandate; on: 'machine' | 'task'; m: Model }) {
  const select = useCompute((s) => s.select);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const name = (unit: string) => m.units[unit]?.name ?? unit;
  const other =
    on === 'machine' ? (
      <button type="button" className="cx-link" onClick={() => select({ kind: 'task', id: mandate.agent })}>
        {mandate.agent_name}
      </button>
    ) : (
      <button type="button" className="cx-link" onClick={() => select({ kind: 'machine', id: mandate.machine })}>
        {mandate.machine_name}
      </button>
    );

  async function revoke() {
    const ok = await confirmAction({
      title: `Revoke for ${mandate.agent_name}?`,
      body:
        `${mandate.agent_name} can no longer open bridges of ${mandate.machine_name} without asking, and its own access closes. ` +
        'The bridges it opened for other agents stay open.',
      confirmLabel: 'Revoke',
      danger: true,
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      await unwrap(api.POST('/api/bridge/mandates/{mandate_id}/revoke', { params: { path: { mandate_id: mandate.id } } }));
      await useCompute.getState().load();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="cx-mandate" role="group" aria-label={`${mandate.agent_name} manages ${mandate.machine_name}`}>
      <div className="cx-mandate__head">
        <UserCog size={15} className="cx-mandate__icon" />
        <span className="cx-mandate__who">{other}</span>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void revoke()}>
          Revoke
        </Button>
      </div>
      <div className="cx-sheet__note">
        Opens and closes what you offer to agents in {mandate.scope_name}, without asking each time. You approved it on{' '}
        {when(mandate.approved_at)}.
      </div>
      {mandate.access.length > 0 && (
        <div className="cx-mandate__access">
          <span className="cx-dot cx-dot--mandate" aria-hidden /> Own access to look after it: {mandate.access.map(name).join(', ')}
        </div>
      )}
      {mandate.needs_restart.length > 0 && (
        <div className="cx-sheet__note">
          Its session does not see {mandate.needs_restart.map(name).join(', ')} before one restart (its Bridge menu offers it).
        </div>
      )}
      <Activity actions={mandate.actions} />
      <ErrorText error={error} />
    </div>
  );
}

/** The current approvals of a machine or an agent, and the ended ones folded away. */
export function Mandates({ mandates, on, m }: { mandates: Mandate[]; on: 'machine' | 'task'; m: Model }) {
  const active = mandates.filter((x) => x.state === 'active');
  const ended = mandates.filter((x) => x.state === 'ended');
  if (!mandates.length) return null;
  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">{on === 'machine' ? 'Managed by' : 'Manages the bridges of'}</h3>
      {active.map((x) => (
        <Card key={x.id} mandate={x} on={on} m={m} />
      ))}
      {!active.length && <div className="cx-sheet__note">{on === 'machine' ? 'No agent now.' : 'No machine now.'}</div>}
      {ended.length > 0 && (
        <details>
          <summary className="cx-sheet__note">Ended approvals ({ended.length})</summary>
          {ended.map((x) => (
            <div key={x.id} className="cx-mandate cx-mandate--ended">
              <div className="cx-mandate__head">
                <span className="cx-mandate__who">{on === 'machine' ? x.agent_name : x.machine_name}</span>
                <Badge>ended {x.ended_at ? when(x.ended_at) : ''}</Badge>
              </div>
              <div className="cx-sheet__note">{x.end_reason}</div>
              <Activity actions={x.actions} />
            </div>
          ))}
        </details>
      )}
    </section>
  );
}
