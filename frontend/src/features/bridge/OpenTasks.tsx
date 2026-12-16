/**
 * Drop-downs with the tasks that have a bridge open now, and those that only have it switched on
 * for when they run again; each with a way to close it.
 */
import { useState } from 'react';
import { Badge, Button, ErrorText } from '../../ui';
import { toggleTarget, toneOf, type Bridge } from './store';

const count = (n: number) => `${n} ${n === 1 ? 'task' : 'tasks'}`;

export function OpenTasks({ bridge, tasks }: { bridge: string; tasks: Bridge['open'] }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const open = tasks.filter((t) => t.active);
  const later = tasks.filter((t) => !t.active);

  async function close(agent: string) {
    setBusy(true);
    setError(null);
    try {
      await toggleTarget(agent, bridge, false);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const list = (title: string, items: Bridge['open'], badge: boolean) => (
    <details>
      <summary className="ad-bridge__note">{title}</summary>
      {items.map((t) => (
        <div key={t.agent} className="ad-bridge__target">
          <span>{t.name}</span>
          {t.by_mandate && <Badge title="It manages this machine's bridges: access to look after it">looks after it</Badge>}
          <span className="ad-bridge__note">{t.project}</span>
          {badge && <Badge tone={toneOf(t.state)}>{t.state}</Badge>}
          <Button size="sm" variant="ghost" disabled={busy} aria-label={`Close for ${t.name}`} onClick={() => void close(t.agent)}>
            Close
          </Button>
        </div>
      ))}
    </details>
  );

  return (
    <div>
      {open.length ? list(`Open in ${count(open.length)}`, open, true) : <div className="ad-bridge__note">Open in no task</div>}
      {later.length > 0 && list(`Switched on in ${count(later.length)} not using it now`, later, false)}
      <ErrorText error={error} />
    </div>
  );
}
