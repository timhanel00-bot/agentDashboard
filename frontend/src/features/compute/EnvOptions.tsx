/** Settings shared by the form for a new environment and the editor of one: limits, and the
 * rarer keys behind "Advanced". */
import { ChevronRight, RotateCw } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import type { Schemas } from '../../api/types';
import { Button, Checkbox, ErrorText, Field, Select, Spinner, TextArea, TextInput } from '../../ui';
import { Limits, LimitsLocked } from '../bridge/Limits';
import { limitText, NO_LIMIT, type LimitValues } from '../bridge/limits';
import { UpdateAction } from './Banner';
import type { Gateway, Unit } from './derive';
import { changeLimits, connectUnit, stopUnit } from './store';

export type Options = Schemas['EnvironmentOptions'];

export const limitsOf = (u: { cpus: number | null; memory: string | null }): LimitValues => ({ cpus: u.cpus, memory: u.memory });

/** A new environment starts without a limit, unless its machine has one: then that counts. */
export const startLimits = (machine: Unit | null): LimitValues =>
  machine && (machine.cpus !== null || machine.memory !== null) ? { cpus: null, memory: null } : NO_LIMIT;

/** Why CPUs and memory cannot be limited for a unit; '' when they can be, as far as it goes. */
export function noLimitsReason(unit: Unit): string {
  if (unit.jobs) return 'Its containers run in Slurm jobs: what each may use is asked for when the job starts.';
  if (unit.runtime !== 'docker') return 'CPUs and memory can be limited for Docker containers only. This one uses what the host gives it.';
  return '';
}

/** The limit controls, or why there are none here. `unit` is the machine or the environment. */
export function LimitsField({
  unit,
  gateway,
  value,
  inherited,
  disabled,
  onChange,
}: {
  unit: Unit;
  gateway: Gateway;
  value: LimitValues;
  inherited: LimitValues | null;
  disabled?: boolean;
  onChange: (value: LimitValues) => void;
}) {
  const reason = noLimitsReason(unit);
  if (reason) return <div className="cx-sheet__note">{reason}</div>;
  if (!gateway.limits) {
    return (
      <LimitsLocked action={<UpdateAction gateway={gateway} compact />}>
        CPUs and memory cannot be set yet: the gateway runs an older computeMCP, which gives every container 1 core and 20 GB.
      </LimitsLocked>
    );
  }
  return <Limits value={value} inherited={inherited} disabled={disabled} onChange={onChange} />;
}

/** Why docker flags cannot be set for a unit; '' when they can be. */
export function noFlagsReason(unit: Unit): string {
  if (unit.runtime !== 'docker') return '';
  if (unit.jobs) return 'Not for containers in Slurm jobs: the job, not the gateway, decides what they may use.';
  return '';
}

const FLAGS_HINT =
  'One flag per line, as --flag=value. For example --memory-swap=2g with 2 GB of memory gives a container without swap, ' +
  'as CI runners have (--memory-swap is memory plus swap). Docker cannot change these flags on a container: a change takes effect at ' +
  'the next start, which creates the container anew from its image. Its home folder stays; software installed elsewhere in it is gone. ' +
  'The gateway refuses flags it sets itself (--memory, --cpus, --gpus, ...) and flags that reach the host (--privileged, --volume, ' +
  '--network, ...), and says why for each.';

const flagsText = (flags: string[] | null | undefined) => (flags ?? []).join('\n');

/** Further `docker create` flags of a container, one per line; null: as the machine, or none. */
export function DockerFlags({
  unit,
  gateway,
  value,
  inherited,
  disabled,
  onChange,
}: {
  unit: Unit;
  gateway: Gateway;
  value: string[] | null;
  inherited: string[] | null;
  disabled?: boolean;
  onChange: (value: string[] | null) => void;
}) {
  const [text, setText] = useState(flagsText(value));
  // Another unit or a saved value: the text follows; typing keeps its own blank lines.
  const key = JSON.stringify(value);
  useEffect(() => {
    if (JSON.stringify(parseFlags(text)) !== key) setText(flagsText(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  if (unit.runtime !== 'docker') return null;
  const reason = noFlagsReason(unit);
  return (
    <Field label="Docker flags" hint={!reason && gateway.docker_args ? FLAGS_HINT : undefined}>
      {(id) =>
        reason ? (
          <div className="cx-sheet__note">{reason}</div>
        ) : !gateway.docker_args ? (
          <LimitsLocked action={<UpdateAction gateway={gateway} compact />}>
            Docker flags cannot be set yet: the gateway runs an older computeMCP that does not know them.
          </LimitsLocked>
        ) : (
          <TextArea
            id={id}
            rows={3}
            spellCheck={false}
            value={text}
            placeholder={inherited?.length ? `as the machine:\n${flagsText(inherited)}` : '--memory-swap=2g'}
            disabled={disabled}
            onChange={(e) => {
              setText(e.target.value);
              onChange(parseFlags(e.target.value));
            }}
          />
        )
      }
    </Field>
  );
}

/** The flags of the text, one per line; null when there are none. */
export function parseFlags(text: string): string[] | null {
  const flags = text
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);
  return flags.length ? flags : null;
}

const BUILD = [
  { value: '', label: 'as the machine' },
  { value: 'login', label: 'on the login host' },
  { value: 'compute', label: 'on the first compute node of a job' },
];
const YES_NO = [
  { value: '', label: 'as the machine' },
  { value: 'true', label: 'yes' },
  { value: 'false', label: 'no' },
];

export const EMPTY_OPTIONS: Options = {
  cpus: null,
  memory: null,
  docker_args: null,
  host_home: null,
  auto_connect: null,
  sandbox: null,
  build_location: null,
};

/** A home folder as the backend takes it: an absolute path without spaces, or empty. */
export const badHome = (value: string | null) => !!value && !/^\/[A-Za-z0-9_./@+-]+$/.test(value);

/** Home folder, connecting at the gateway's start, further docker flags, and how Apptainer
 * builds the container. */
export function MoreOptions({
  machine,
  gateway,
  value,
  disabled,
  onChange,
}: {
  machine: Unit;
  gateway: Gateway;
  value: Options;
  disabled?: boolean;
  onChange: (value: Options) => void;
}) {
  const bad = badHome(value.host_home);
  return (
    <>
      <Field
        label="Home folder on the host"
        hint={
          bad
            ? 'Use an absolute path without spaces, such as /data/me/home.'
            : 'Empty: a folder of its own. A given one is shared with everything else that uses it.'
        }
      >
        {(id) => (
          <TextInput
            id={id}
            value={value.host_home ?? ''}
            placeholder="a folder of its own"
            aria-invalid={bad || undefined}
            disabled={disabled}
            onChange={(e) => onChange({ ...value, host_home: e.target.value.trim() || null })}
          />
        )}
      </Field>
      <Checkbox
        label="Connect when the gateway starts"
        checked={value.auto_connect === true}
        disabled={disabled || machine.second_factor}
        onChange={(on) => onChange({ ...value, auto_connect: on || null })}
      />
      {machine.second_factor && <div className="cx-sheet__note">Not for a login that asks for a one-time code.</div>}
      <DockerFlags
        unit={machine}
        gateway={gateway}
        value={value.docker_args ?? null}
        inherited={machine.docker_args ?? null}
        disabled={disabled}
        onChange={(docker_args) => onChange({ ...value, docker_args })}
      />
      {machine.runtime === 'apptainer' && (
        <>
          <Field label="Writable copy of the image (sandbox)">
            {(id) => (
              <Select
                id={id}
                options={YES_NO}
                value={value.sandbox === null ? '' : String(value.sandbox)}
                disabled={disabled}
                onChange={(e) => onChange({ ...value, sandbox: e.target.value ? e.target.value === 'true' : null })}
              />
            )}
          </Field>
          <Field
            label="Build the image"
            hint={
              machine.jobs ? 'On a compute node when its processors differ from the login host.' : 'A compute node needs a Slurm machine.'
            }
          >
            {(id) => (
              <Select
                id={id}
                options={machine.jobs ? BUILD : BUILD.slice(0, 2)}
                value={value.build_location ?? ''}
                disabled={disabled}
                onChange={(e) => onChange({ ...value, build_location: (e.target.value || null) as Options['build_location'] })}
              />
            )}
          </Field>
        </>
      )}
    </>
  );
}

/** A part of a form that is closed at first; `open` when something in it is set already. */
export function Advanced({ open: initial = false, summary, children }: { open?: boolean; summary?: string; children: ReactNode }) {
  const [open, setOpen] = useState(initial);
  return (
    <div className="cx-more">
      <button type="button" className="cx-more__head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronRight size={13} className={open ? 'cx-more__icon--open' : undefined} /> Advanced
        {!open && summary && <span className="cx-more__summary">{summary}</span>}
      </button>
      {open && <div className="cx-more__body">{children}</div>}
    </div>
  );
}

/** "may use 16 cores, 64 GB (from the machine)", for the facts of a unit; null where limits do
 * not apply. */
export function limitsLine(unit: Unit): string | null {
  if (unit.jobs || unit.runtime !== 'docker') return null;
  const none = unit.cpus === null && unit.memory === null;
  if (none) return `${limitText(limitsOf(unit))}: computeMCP's default`;
  const partly = unit.cpus === null || unit.memory === null ? ' (the rest is computeMCP’s default)' : '';
  const inherited = unit.parent && unit.own.cpus === null && unit.own.memory === null ? ', from the machine' : '';
  return `${limitText(limitsOf(unit))}${inherited}${partly}`;
}

/** The keys of `now` that differ from `before`, for a PATCH that leaves the rest alone. Lists
 * count by their content. */
export function changedKeys<T extends object>(before: T, now: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(now).filter(([k, v]) => JSON.stringify(v ?? null) !== JSON.stringify(before[k as keyof T] ?? null)),
  ) as Partial<T>;
}

/** The summary of the "Advanced" part for a machine's environments. */
export const advancedSummary = (machine: Unit) =>
  machine.runtime === 'apptainer' ? 'home folder, start, build' : machine.runtime === 'docker' && !machine.jobs ? 'home folder, start, docker flags' : 'home folder, start';

/** What was saved but waits for the container's next start, with the way there. */
export function NextStart({ note, unit, onDone }: { note: string; unit: Unit; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!note) return null;
  const running = unit.route === 'connected';
  async function restart() {
    setBusy(true);
    setError(null);
    try {
      if (!(await stopUnit(unit.id, unit.name))) return;
      // A login with a one-time code cannot be made without the user.
      if (!unit.second_factor) await connectUnit(unit.id);
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="cx-sheet__notice" role="status">
      {note}
      {running && (
        <div className="cx-sheet__row">
          <Button size="sm" disabled={busy} onClick={() => void restart()}>
            <RotateCw size={13} /> {unit.second_factor ? 'Stop it now' : 'Stop and connect'}
          </Button>
          {busy && <Spinner />}
        </div>
      )}
      <ErrorText error={error} />
    </div>
  );
}

/** CPUs, memory and docker flags of a machine's default container, changed on the spot. */
export function MachineLimits({ machine, gateway }: { machine: Unit; gateway: Gateway }) {
  const saved = { ...limitsOf(machine), docker_args: machine.docker_args ?? null };
  const [value, setValue] = useState(saved);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const savedKey = JSON.stringify(saved);
  useEffect(() => setValue(JSON.parse(savedKey) as typeof saved), [machine.id, savedKey]);
  const changes = changedKeys(saved, value);
  const changed = Object.keys(changes).length > 0;
  async function save() {
    setBusy(true);
    setError(null);
    try {
      setNote((await changeLimits(machine.id, changes)).note || 'Saved.');
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="cx-editor">
      <LimitsField unit={machine} gateway={gateway} value={value} inherited={null} disabled={busy} onChange={(v) => setValue({ ...value, ...v })} />
      <DockerFlags
        unit={machine}
        gateway={gateway}
        value={value.docker_args}
        inherited={null}
        disabled={busy}
        onChange={(docker_args) => setValue({ ...value, docker_args })}
      />
      {machine.can_have_environments && !noLimitsReason(machine) && (
        <div className="cx-sheet__note">Its environments get the same, unless they have values of their own.</div>
      )}
      {changed && (
        <div className="cx-sheet__row">
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void save()}>
            Save
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setValue(saved)}>
            Undo
          </Button>
          {busy && <Spinner />}
        </div>
      )}
      {!changed && <NextStart note={note} unit={machine} onDone={() => setNote('')} />}
      <ErrorText error={error} />
    </div>
  );
}
