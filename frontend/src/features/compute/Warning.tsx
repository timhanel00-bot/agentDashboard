/**
 * What does not work on a machine and why, with the way to the block of its file that decides it.
 * `useProblem` is the one for Apptainer, from the dashboard's search on the host and the last
 * connect errors (status.ts).
 */
import { AlertTriangle, FileCode2, Search } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { Button, ErrorText, Spinner } from '../../ui';
import type { Unit } from './derive';
import { apptainerLine, apptainerProblem } from './status';
import { searchApptainer, useCompute } from './store';

/** Opens the editor at `table` of the file that defines `machine`; `lines` show next to it. */
export function EditConfig({
  machine,
  table = `targets.${machine}`,
  lines,
  label = 'Edit config',
  primary = false,
}: {
  machine: string;
  table?: string;
  lines?: string[];
  label?: string;
  primary?: boolean;
}) {
  const config = useCompute((s) => s.config);
  const loadConfig = useCompute((s) => s.loadConfig);
  const openFile = useCompute((s) => s.openFile);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    loadConfig().catch(setError);
  }, [loadConfig]);
  const file = config?.files.find((f) => f.targets.includes(machine));
  if (error != null) return <ErrorText error={error} />;
  const button = (
    <Button
      size="sm"
      variant={primary ? 'primary' : undefined}
      disabled={!file || !!file.reason}
      title={file?.reason || (file ? `Edit ${file.name} here, every setting included` : 'No file of the gateway defines it')}
      onClick={() => file && openFile(file.name, table, lines)}
    >
      <FileCode2 size={13} /> {label}
    </Button>
  );
  if (!primary || !file?.reason) return button;
  return (
    <>
      {button}
      <span className="cx-sheet__note">
        {file.path}: {file.reason}
      </span>
    </>
  );
}

export function Warning({
  what,
  why,
  todo,
  machine,
  table,
  lines,
  children,
}: {
  what: string;
  why: string;
  /** What the user can do, when it is not obvious. */
  todo?: string;
  /** The machine whose file decides it, and the table there. */
  machine: string;
  table?: string;
  /** Lines to show next to the editor. */
  lines?: string[];
  /** More buttons. */
  children?: ReactNode;
}) {
  return (
    <div className="cx-warning" role="note" aria-label={what}>
      <AlertTriangle size={14} />
      <div className="cx-warning__text">
        <strong>{what}</strong>
        <p>{why}</p>
        {todo && <p>{todo}</p>}
        <div className="cx-sheet__row">
          <EditConfig primary machine={machine} table={table} lines={lines} />
          {children}
        </div>
      </div>
    </div>
  );
}

/** Looks on the host again, and writes what it finds when the machine has no setup lines. */
export function SearchApptainer({ machine, label }: { machine: Unit; label: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const running = busy || !!machine.apptainer?.running;
  async function search() {
    setBusy(true);
    setError(null);
    try {
      await searchApptainer(machine.id);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button size="sm" disabled={running} onClick={() => void search()}>
        {running ? <Spinner /> : <Search size={13} />} {running ? 'Searching the host…' : label}
      </Button>
      <ErrorText error={error} />
    </>
  );
}

/** Whether Apptainer works on the machine: a warning, or one quiet line when it was set up. */
export function ApptainerNote({ machine, units }: { machine: Unit; units: Unit[] }) {
  const select = useCompute((s) => s.select);
  const problem = apptainerProblem(machine, units);
  if (problem)
    return (
      <Warning {...problem} machine={machine.id} table={`targets.${machine.id}.bundle`}>
        <SearchApptainer machine={machine} label="Search again" />
      </Warning>
    );
  if (machine.apptainer?.running)
    return (
      <div className="cx-sheet__note cx-searching">
        <Spinner /> Looking for Apptainer on {machine.host || machine.name}…
      </div>
    );
  const line = apptainerLine(machine);
  if (!line) return null;
  return (
    <div className="cx-sheet__note">
      {line}{' '}
      <button type="button" className="cx-link" onClick={() => select({ kind: 'machine', id: machine.id, at: 'setup' })}>
        Setup lines
      </button>
    </div>
  );
}
