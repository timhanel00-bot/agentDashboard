/**
 * Folders of a Slurm cluster: what agents ask for, what they have, and giving one that nobody
 * asked for. On the machine (every agent) and on the task (its own).
 */
import { Folder as FolderIcon } from 'lucide-react';
import { useState } from 'react';
import { Badge, Button, Checkbox, ErrorText, Select, TextInput, confirmAction } from '../../ui';
import { ACCESS, revokeFolder, shareFolder, type Folder, type FolderRequest } from '../bridge/folders';
import { DecideFolder } from '../bridge/FolderRequests';
import type { Model } from './derive';
import { useCompute } from './store';

const reload = () => useCompute.getState().load();

export const badFolder = (path: string) => path !== '' && (!path.startsWith('/') || path === '/');

function AgentLink({ id, name }: { id: string; name: string }) {
  const select = useCompute((s) => s.select);
  return (
    <button type="button" className="cx-link" onClick={() => select({ kind: 'task', id })}>
      {name || id}
    </button>
  );
}

function Waiting({ request: r }: { request: FolderRequest }) {
  return (
    <div className="cx-mandate" role="group" aria-label={`${r.agent_name} asks for ${r.path}`}>
      <div className="cx-mandate__head">
        <FolderIcon size={15} className="cx-mandate__icon" />
        <code className="cx-mandate__who">{r.path}</code>
        <Badge tone="warning">asked for</Badge>
      </div>
      <div className="cx-sheet__note">
        <AgentLink id={r.agent} name={r.agent_name ?? ''} /> wants to {r.access === 'rw' ? 'read and write' : 'read'} it in its jobs on{' '}
        {r.unit_name || r.unit}: “{r.reason}”
      </div>
      <DecideFolder request={r} />
    </div>
  );
}

function Given({ folder: f }: { folder: Folder }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function revoke() {
    const ok = await confirmAction({
      title: `Take ${f.path} away from ${f.agent_name}?`,
      body: 'New jobs start without it. Jobs that run with it keep it until they end. Nothing in the folder changes.',
      confirmLabel: 'Take it back',
      danger: true,
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      const running = await revokeFolder(f.id);
      await reload();
      if (running)
        await confirmAction({
          title: 'Running jobs still have the folder',
          body: `${running} job${running === 1 ? '' : 's'} of ${f.agent_name} started with ${f.path} and keep${running === 1 ? 's' : ''} it until the end. Cancel ${running === 1 ? 'it' : 'them'} in the Compute view to end that now.`,
          confirmLabel: 'OK',
          cancelLabel: '',
        });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="cx-mandate" role="group" aria-label={`${f.agent_name} has ${f.path}`}>
      <div className="cx-mandate__head">
        <FolderIcon size={15} className="cx-mandate__icon" />
        <code className="cx-mandate__who">{f.path}</code>
        <Badge>{ACCESS[f.access]}</Badge>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void revoke()}>
          Revoke
        </Button>
      </div>
      <div className="cx-sheet__note">
        <AgentLink id={f.agent} name={f.agent_name ?? ''} /> on {f.unit_name || f.unit}
        {f.approved_by && f.approved_by !== 'user' ? `, approved by ${f.approved_by_name}` : ', approved by you'}
      </div>
      <ErrorText error={error} />
    </div>
  );
}

/** Give a folder to an agent that has a unit of the machine open. */
function Give({ machine, m }: { machine: string; m: Model }) {
  const takers = Object.values(m.units)
    .filter((u) => (u.parent ?? u.id) === machine)
    .flatMap((u) => u.open.filter((t) => t.active).map((t) => ({ value: `${t.agent} ${u.id}`, label: `${t.name} on ${u.name}` })));
  const [to, setTo] = useState('');
  const [path, setPath] = useState('');
  const [write, setWrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!takers.length) return <div className="cx-sheet__note">Open a bridge of this machine for a task to give it a folder.</div>;
  const chosen = takers.some((t) => t.value === to) ? to : takers[0].value;
  async function give() {
    const [agent, unit] = chosen.split(' ');
    setBusy(true);
    setError(null);
    try {
      await shareFolder({ agent, unit, path, access: write ? 'rw' : 'ro' });
      setPath('');
      setWrite(false);
      await reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <details>
      <summary className="cx-sheet__note">Give a folder</summary>
      <div className="cx-folder-form">
        <Select aria-label="Task" value={chosen} options={takers} disabled={busy} onChange={(e) => setTo(e.target.value)} />
        <TextInput
          aria-label="Folder on the cluster"
          placeholder="/project/data"
          value={path}
          aria-invalid={badFolder(path) || undefined}
          disabled={busy}
          onChange={(e) => setPath(e.target.value.trim())}
        />
        <Checkbox label="May write there" checked={write} disabled={busy} onChange={setWrite} />
        <Button size="sm" variant="primary" disabled={busy || !path || badFolder(path)} onClick={() => void give()}>
          Give
        </Button>
        <ErrorText error={error} />
      </div>
    </details>
  );
}

export function Folders({ m, machine, agent }: { m: Model; machine?: string; agent?: string }) {
  const mine = (x: { machine: string; agent: string }) => (machine ? x.machine === machine : x.agent === agent);
  const waiting = m.topology.folder_requests.filter(mine);
  const given = m.topology.folders.filter(mine);
  if (!machine && !waiting.length && !given.length) return null;
  return (
    <section className="cx-sheet__section" aria-label="Folders on the cluster">
      <h3 className="cx-sheet__h">Folders on the cluster</h3>
      {machine && (
        <div className="cx-sheet__note">
          Jobs see only their own home folder. Agents that hold folders.request ask for more; a folder is theirs until you take it back or the
          bridge closes.
        </div>
      )}
      {waiting.map((r) => (
        <Waiting key={r.id} request={r} />
      ))}
      {given.map((f) => (
        <Given key={f.id} folder={f} />
      ))}
      {machine && <Give machine={machine} m={m} />}
    </section>
  );
}
