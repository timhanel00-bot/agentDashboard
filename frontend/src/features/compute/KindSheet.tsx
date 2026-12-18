/**
 * Job kinds in the side sheet: a new one for an environment (place one the machine has, or pick
 * a partition for a preset from the shelf), and the panel of one kind.
 */
import { Boxes, Check, Layers, LogIn, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Button, Checkbox, ErrorText, Field, Spinner, TextInput, confirmAction } from '../../ui';
import type { Schemas } from '../../api/types';
import type { Model, Unit } from './derive';
import {
  draft,
  fit,
  gpuLimits,
  hasGpus,
  KIND_PRESETS,
  kindColour,
  kindsOf,
  loadWords,
  nodeOf,
  placed,
  ranked,
  resized,
  shapeWords,
  sizeWords,
  timeRange,
  withKind,
  without,
  withoutKind,
  type JobKind,
  type JobKinds,
  type Partition,
} from './kinds';
import { formatTime, memoryWords, parseTime, refusal, timeWords } from './slurm';
import { findClusterName, loadPartitions, openLogin, previewAllocation, saveJobKinds, useCompute } from './store';

type Partitions = Schemas['Partitions'];

const nameOf = (m: Model, unit: string) => {
  const u = m.units[unit];
  return u ? (u.parent ? u.name : `${u.name} (default)`) : unit;
};

function Head({ colour, title, sub }: { colour: string; title: ReactNode; sub: ReactNode }) {
  return (
    <div className="cx-sheet__head" style={{ ['--cx-unit' as string]: colour }}>
      <span className="cx-sheet__icon cx-sheet__icon--unit">
        <Layers size={16} />
      </span>
      <div className="cx-sheet__titles">
        <div className="cx-sheet__title">{title}</div>
        <div className="cx-sheet__sub">{sub}</div>
      </div>
    </div>
  );
}

/** Runs `work`, keeping what it refuses. */
function useSaving() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function run(work: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await work();
      return true;
    } catch (e) {
      setError(refusal(e).message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, run };
}

// ------------------------------------------------------------------------------- a new kind

export function NewKindSheet({ unit, presetId, m }: { unit: Unit; presetId: string; m: Model }) {
  const select = useCompute((s) => s.select);
  const kinds = kindsOf(m.topology.job_kinds, unit);
  const machine = unit.parent ?? unit.id;
  const machineName = m.units[machine]?.name ?? machine;
  const preset = KIND_PRESETS.find((p) => p.id === presetId) ?? KIND_PRESETS[KIND_PRESETS.length - 1];
  const saving = useSaving();
  if (!kinds)
    return (
      <>
        <Head colour="var(--color-text-faint)" title="Job kind" sub={<>for {nameOf(m, unit.id)}</>} />
        <div className="cx-sheet__note">
          {machineName} runs its containers on the login host. Job kinds are for machines that run them in Slurm jobs.
        </div>
      </>
    );
  const others = kinds.kinds.filter((k) => !k.units.includes(unit.id));
  const show = (name: string) => select({ kind: 'job-kind', id: `${machine}/${name}`, machine, name });
  return (
    <>
      <Head colour={kindColour(preset.id)} title={`Job kind for ${nameOf(m, unit.id)}`} sub={<>on {machineName} · what its jobs ask Slurm for</>} />
      {!kinds.editable ? (
        <div className="cx-sheet__note cx-sheet__note--warn">{kinds.reason}</div>
      ) : !kinds.ready ? (
        <TurnOn kinds={kinds} name={machineName} />
      ) : (
        <>
          {others.length > 0 && (
            <section className="cx-sheet__section">
              <h3 className="cx-sheet__h">Kinds {machineName} has</h3>
              <div className="cx-sheet__list">
                {others.map((kind) => (
                  <button
                    key={kind.name}
                    type="button"
                    className="cx-sheet__unit"
                    style={{ ['--cx-unit' as string]: kindColour(kind.name) }}
                    disabled={saving.busy}
                    title={`Jobs of ${nameOf(m, unit.id)} may be of this kind as well`}
                    onClick={() =>
                      void saving.run(() => saveJobKinds(machine, placed(kinds, kind.name, unit.id, true))).then((ok) => ok && show(kind.name))
                    }
                  >
                    <span className="cx-sheet__swatch" />
                    {kind.name}
                    <span className="cx-sheet__state">
                      {sizeWords(kind)} · {kind.partition}
                    </span>
                  </button>
                ))}
              </div>
              <ErrorText error={saving.error} />
            </section>
          )}
          <FromPartition unit={unit} kinds={kinds} preset={preset} m={m} onMade={show} />
        </>
      )}
    </>
  );
}

/** Before a machine's first kind: Slurm's name of the cluster, which the gateway needs. */
function TurnOn({ kinds, name }: { kinds: JobKinds; name: string }) {
  const [cluster, setCluster] = useState(kinds.cluster);
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState('');
  const saving = useSaving();
  async function ask() {
    setAsking(true);
    setProblem('');
    try {
      const found = await findClusterName(kinds.machine);
      if (found.cluster) setCluster(found.cluster);
      setProblem(found.problem ?? '');
    } catch (e) {
      setProblem(refusal(e).message);
    } finally {
      setAsking(false);
    }
  }
  useEffect(() => {
    if (!kinds.cluster) void ask();
    // Asked once when the sheet opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kinds.machine]);
  const ok = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(cluster);
  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">First, the cluster's name</h3>
      <div className="cx-sheet__note">
        The gateway tells its jobs apart by the name Slurm has for this cluster. The dashboard reads it on the login host (
        <code>scontrol show config</code>, <code>ClusterName</code>). Nothing changes for the jobs of {name} until it has a job kind.
      </div>
      <Field label="Slurm's name of the cluster">
        {(id) => (
          <TextInput
            id={id}
            value={cluster}
            placeholder={asking ? 'asking the login host…' : 'ClusterName'}
            disabled={asking || saving.busy}
            onChange={(e) => setCluster(e.target.value.trim())}
          />
        )}
      </Field>
      {problem && <div className="cx-sheet__note cx-sheet__note--warn">{problem}</div>}
      <div className="cx-sheet__row">
        <Button
          size="sm"
          variant="primary"
          disabled={!ok || asking || saving.busy}
          onClick={() =>
            void saving.run(() =>
              saveJobKinds(kinds.machine, {
                cluster,
                kinds: [],
                default: '',
                shared: '',
                max_jobs: kinds.max_jobs,
              }),
            )
          }
        >
          <Check size={13} /> Use job kinds on {name}
        </Button>
        <Button size="sm" disabled={asking || saving.busy} onClick={() => void ask()}>
          <RefreshCw size={13} /> Ask again
        </Button>
        {(asking || saving.busy) && <Spinner />}
      </div>
      <ErrorText error={saving.error} />
    </section>
  );
}

function FromPartition({
  unit,
  kinds,
  preset,
  m,
  onMade,
}: {
  unit: Unit;
  kinds: JobKinds;
  preset: (typeof KIND_PRESETS)[number];
  m: Model;
  onMade: (name: string) => void;
}) {
  const machine = kinds.machine;
  const [found, setFound] = useState<Partitions | null>(null);
  const [failed, setFailed] = useState('');
  const [picked, setPicked] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [byHand, setByHand] = useState(false);
  const login = useSaving();
  const saving = useSaving();
  const loginState = m.units[machine]?.login;
  async function load() {
    setFailed('');
    try {
      setFound(await loadPartitions(machine));
    } catch (e) {
      setFailed(refusal(e).message);
      setFound({ partitions: [], problem: '', needs_login: false, observed: null });
    }
  }
  useEffect(() => {
    void load();
    // Again when the login opens or closes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [machine, loginState]);

  const taken = kinds.kinds.map((k) => k.name);
  const list = useMemo(() => ranked(found?.partitions ?? [], preset), [found, preset]);
  const partition = list.find((p) => p.name === picked) ?? null;
  const made = partition ? draft(partition, preset, taken, unit.id) : null;
  const kind = made ? { ...made, name: name || made.name } : null;
  const nameOk = !!kind && /^[a-z0-9][a-z0-9-]{0,30}$/.test(kind.name) && !taken.includes(kind.name);
  const bare = without(kinds).filter((u) => u !== unit.id);
  const first = kinds.kinds.length === 0;
  const others = kinds.units.filter((u) => u !== unit.id);
  const needsFactor = !!m.units[unit.id]?.second_factor;

  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">
        New: {preset.short} <span className="cx-sheet__h-note">{preset.title.toLowerCase()}</span>
      </h3>
      {!found && <Spinner />}
      {found?.needs_login && (
        <>
          <div className="cx-sheet__note">The partitions are read over the login of {m.units[machine]?.name ?? machine}, which is closed.</div>
          <div className="cx-sheet__row">
            <Button
              size="sm"
              variant="primary"
              disabled={login.busy || needsFactor}
              title={needsFactor ? "This login asks for a one-time code: open it in the environment's panel" : 'Log in without starting a job'}
              onClick={() => void login.run(() => openLogin(unit.id)).then(() => load())}
            >
              <LogIn size={13} /> Open the login
            </Button>
            {login.busy && <Spinner />}
          </div>
          {needsFactor && (
            <div className="cx-sheet__note">This login asks for a one-time code: open it in the environment's panel, then come back.</div>
          )}
          <ErrorText error={login.error} />
        </>
      )}
      {(found?.problem && !found.needs_login) || failed ? (
        <div className="cx-sheet__note cx-sheet__note--warn">{failed || found?.problem}</div>
      ) : null}
      {list.length > 0 && (
        <div className="cx-partitions" role="listbox" aria-label="Partitions">
          {list.map((p) => (
            <PartitionRow
              key={p.name}
              partition={p}
              fits={fit(p, preset)}
              gpu={preset.gpu}
              selected={p.name === picked}
              onPick={() => (setPicked(p.name), setName(''))}
            />
          ))}
        </div>
      )}
      {found && !found.needs_login && (
        <div className="cx-sheet__row">
          <button type="button" className="cx-link" onClick={() => void load()}>
            <RefreshCw size={11} /> Read the partitions again
          </button>
          <button type="button" className="cx-link" aria-expanded={byHand} onClick={() => setByHand(!byHand)}>
            {byHand ? 'Hide' : 'Not in the list? Type it'}
          </button>
        </div>
      )}
      {found?.needs_login && !byHand && (
        <button type="button" className="cx-link" onClick={() => setByHand(true)}>
          Or type the partition and its nodes by hand
        </button>
      )}
      {byHand && (
        <ByHand
          preset={preset}
          onPartition={(p) => (
            setFound((f) => ({
              ...(f ?? { problem: '', needs_login: false, observed: null }),
              partitions: [p, ...(f?.partitions ?? []).filter((x) => x.name !== p.name)],
            })),
            setPicked(p.name),
            setName('')
          )}
        />
      )}
      {kind && partition && (
        <div className="cx-kind-card" style={{ ['--cx-kind' as string]: kindColour(kind.name) }}>
          <Field label="Name" hint="Tasks name it when they submit a job: lower-case letters, digits and dashes.">
            {(id) => <TextInput id={id} value={kind.name} maxLength={31} onChange={(e) => setName(e.target.value.toLowerCase())} />}
          </Field>
          <dl className="cx-facts">
            <dt>Partition</dt>
            <dd>
              <code>{kind.partition}</code>
            </dd>
            <dt>A job gets</dt>
            <dd>{sizeWords(kind)}</dd>
            <dt>For</dt>
            <dd>{timeRange(kind)}</dd>
          </dl>
          {fit(partition, preset) === 1 && preset.gpu === false && (
            <div className="cx-sheet__note cx-sheet__note--warn">These nodes have GPUs: a job without one still takes CPUs and memory there.</div>
          )}
          {first && (
            <div className="cx-sheet__note">
              It becomes the kind of {m.units[machine]?.name ?? machine}'s shared job and its default.
              {others.length > 0 &&
                ` From then on every environment needs a job kind: ${others.map((u) => nameOf(m, u)).join(', ')} ${others.length === 1 ? 'has' : 'have'} none yet, so ${others.length === 1 ? 'its' : 'their'} jobs are refused until you place one there.`}
            </div>
          )}
          {!first && bare.length > 0 && (
            <div className="cx-sheet__note cx-sheet__note--warn">Still without a job kind: {bare.map((u) => nameOf(m, u)).join(', ')}.</div>
          )}
          <div className="cx-sheet__row">
            <Button
              size="sm"
              variant="primary"
              disabled={!nameOk || saving.busy}
              onClick={() => void saving.run(() => saveJobKinds(machine, withKind(kinds, kind))).then((ok) => ok && onMade(kind.name))}
            >
              <Plus size={13} /> Add to {nameOf(m, unit.id)}
            </Button>
            {saving.busy && <Spinner />}
          </div>
          {!nameOk && (
            <div className="cx-sheet__note cx-sheet__note--warn">
              {taken.includes(kind.name) ? 'The machine has a kind of this name.' : 'Lower-case letters, digits and dashes.'}
            </div>
          )}
          <div className="cx-sheet__note">Size, time and who runs the shared job can be changed afterwards.</div>
          <ErrorText error={saving.error} />
        </div>
      )}
    </section>
  );
}

function PartitionRow({
  partition,
  fits,
  gpu,
  selected,
  onPick,
}: {
  partition: Partition;
  fits: 0 | 1 | 2;
  gpu: boolean | null;
  selected: boolean;
  onPick: () => void;
}) {
  const node = nodeOf(partition, gpu === true ? true : null);
  const several = partition.shapes.length > 1;
  const free = partition.nodes ? (partition.idle + partition.mixed * 0.5) / partition.nodes : 0;
  return (
    <button
      type="button"
      role="option"
      aria-selected={selected}
      className={`cx-partition${selected ? ' cx-partition--selected' : ''}${fits === 0 ? ' cx-partition--no' : ''}`}
      disabled={fits === 0}
      title={
        fits === 0
          ? gpu === true && partition.up
            ? 'Its nodes have no GPUs'
            : 'Slurm does not take jobs here now'
          : partition.kinds.length
            ? `Used by ${partition.kinds.join(', ')}`
            : undefined
      }
      onClick={onPick}
    >
      <span className="cx-partition__name">{partition.name}</span>
      <span className="cx-partition__load">
        <span className="cx-partition__bar" aria-hidden>
          <span style={{ width: `${Math.round(free * 100)}%` }} />
        </span>
        {loadWords(partition)}
      </span>
      <span className="cx-partition__shape">
        {node ? shapeWords(node) : 'nodes unknown'}
        {several ? ' or more' : ''}
      </span>
      <span className="cx-partition__limit">{partition.time_limit ? `up to ${timeWords(partition.time_limit)}` : 'no time limit'}</span>
    </button>
  );
}

/** A partition the cluster did not list (or the login is closed): its name and one node. */
function ByHand({ preset, onPartition }: { preset: (typeof KIND_PRESETS)[number]; onPartition: (p: Partition) => void }) {
  const [name, setName] = useState('');
  const [cpus, setCpus] = useState('');
  const [gpus, setGpus] = useState(preset.gpu ? '1' : '0');
  const [gib, setGib] = useState('');
  const ok = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(name) && Number(cpus) >= 1 && Number(gib) >= 1 && Number(gpus) >= 0;
  return (
    <div className="cx-kind-hand">
      <Field label="Partition">
        {(id) => <TextInput id={id} value={name} placeholder="as sinfo names it" onChange={(e) => setName(e.target.value.trim())} />}
      </Field>
      <div className="cx-kind-grid">
        <Field label="CPUs of a node">
          {(id) => <TextInput id={id} inputMode="numeric" value={cpus} onChange={(e) => setCpus(e.target.value.replace(/\D/g, ''))} />}
        </Field>
        <Field label="GPUs">
          {(id) => <TextInput id={id} inputMode="numeric" value={gpus} onChange={(e) => setGpus(e.target.value.replace(/\D/g, ''))} />}
        </Field>
        <Field label="Memory, GiB">
          {(id) => <TextInput id={id} inputMode="numeric" value={gib} onChange={(e) => setGib(e.target.value.replace(/\D/g, ''))} />}
        </Field>
      </div>
      <Button
        size="sm"
        disabled={!ok}
        onClick={() =>
          onPartition({
            name,
            up: true,
            time_limit: null,
            nodes: 0,
            idle: 0,
            mixed: 0,
            allocated: 0,
            kinds: [],
            shapes: [
              {
                cpus: Number(cpus),
                gpus: Number(gpus),
                gpu_type: '',
                memory_mib: Number(gib) * 1024,
                count: 0,
              },
            ],
          })
        }
      >
        Use it
      </Button>
    </div>
  );
}

// ------------------------------------------------------------------------------- one kind

export function KindSheet({ machine, name, m }: { machine: string; name: string; m: Model }) {
  const select = useCompute((s) => s.select);
  const kinds = (m.topology.job_kinds ?? []).find((k) => k.machine === machine) ?? null;
  const saved = kinds?.kinds.find((k) => k.name === name) ?? null;
  const machineName = m.units[machine]?.name ?? machine;
  const [kind, setKind] = useState<JobKind | null>(saved);
  const [shared, setShared] = useState(kinds?.shared === name);
  const [isDefault, setIsDefault] = useState(kinds?.default === name);
  const [maxJobs, setMaxJobs] = useState(String(kinds?.max_jobs ?? 8));
  const [start, setStart] = useState(saved?.start_time ?? '');
  const [most, setMost] = useState(saved?.max_time ?? '');
  const [gib, setGib] = useState(saved ? String(Math.max(1, Math.round(saved.node_memory_mib / 1024))) : '');
  const saving = useSaving();
  const [line, setLine] = useState<string[] | null>(null);
  const revision = JSON.stringify([saved, kinds?.shared, kinds?.default, kinds?.max_jobs]);
  useEffect(() => {
    setKind(saved);
    setShared(kinds?.shared === name);
    setIsDefault(kinds?.default === name);
    setMaxJobs(String(kinds?.max_jobs ?? 8));
    setStart(saved?.start_time ?? '');
    setMost(saved?.max_time ?? '');
    setGib(saved ? String(Math.max(1, Math.round(saved.node_memory_mib / 1024))) : '');
    // What is saved changed (also by this sheet): start from it again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revision]);
  const on = saved?.units[0];
  useEffect(() => {
    let current = true;
    setLine(null);
    if (on)
      previewAllocation(on, { job_kind: name }).then(
        (p) => current && setLine(p.sbatch),
        () => undefined,
      );
    return () => {
      current = false;
    };
  }, [on, name, revision]);

  if (!kinds || !saved || !kind)
    return (
      <>
        <Head colour="var(--color-text-faint)" title={name} sub={<>job kind of {machineName}</>} />
        <div className="cx-sheet__note">This job kind is gone.</div>
      </>
    );
  const gpu = hasGpus(kind);
  const startMin = parseTime(start);
  const mostMin = parseTime(most);
  const jobs = Number(maxJobs);
  const memory = gpu ? kind.node_memory_mib : Number(gib) * 1024;
  const problems = [
    startMin === null || startMin < 1 ? 'A job needs a time to start with, like 01:00:00 or 30.' : '',
    mostMin === null ? 'The longest time is like 08:00:00 or 1-00:00:00.' : '',
    startMin !== null && mostMin !== null && startMin > mostMin ? 'A job starts with more time than it may have.' : '',
    !gpu && !(Number(gib) >= 1) ? 'A job needs memory.' : '',
    !(jobs >= 1 && jobs <= 1000) ? 'The machine runs between 1 and 1000 jobs at once.' : '',
    !isDefault && kinds.default === name ? 'One kind must be the default: make another one the default instead.' : '',
  ].filter(Boolean);
  const next: JobKind = {
    ...(gpu ? kind : resized(kind, kind.node_cpus, memory || kind.node_memory_mib)),
    start_time: startMin !== null ? formatTime(startMin) : kind.start_time,
    max_time: mostMin !== null ? formatTime(mostMin) : kind.max_time,
  };
  const body = withKind(kinds, next, name, {
    shared: shared ? name : kinds.shared === name ? '' : kinds.shared,
    default: isDefault ? name : kinds.default,
    max_jobs: jobs || kinds.max_jobs,
  });
  const changed =
    JSON.stringify(body) !==
    JSON.stringify(
      withKind(kinds, saved, name, {
        shared: kinds.shared,
        default: kinds.default,
        max_jobs: kinds.max_jobs,
      }),
    );
  const share = gpu
    ? {
        cpus: Math.floor(kind.node_cpus / kind.node_gpus),
        memory: Math.floor(kind.node_memory_mib / kind.node_gpus),
      }
    : null;
  const active = m.topology.jobs.filter(
    (j) => j.job_kind === name && j.state !== 'terminal' && (m.units[j.unit]?.parent ?? j.unit) === machine,
  ).length;
  const bare = without({ ...kinds, kinds: body.kinds as JobKind[] });

  async function remove() {
    const ok = await confirmAction({
      title: `Remove the job kind ${name}?`,
      body:
        `Tasks cannot submit ${name} jobs on ${machineName} any more. ` +
        (active ? `${active} job${active === 1 ? '' : 's'} of this kind ${active === 1 ? 'goes' : 'go'} on until cancelled or out of time. ` : '') +
        (kinds?.kinds.length === 1
          ? 'It is the last kind: the machine goes back to one size for every job, from its Slurm settings.'
          : 'Environments left without a kind have their jobs refused.'),
      confirmLabel: 'Remove it',
      danger: true,
    });
    if (ok && kinds && (await saving.run(() => saveJobKinds(machine, withoutKind(kinds, name))))) select({ kind: 'machine', id: machine });
  }

  return (
    <>
      <Head
        colour={kindColour(name)}
        title={name}
        sub={
          <>
            job kind of{' '}
            <button type="button" className="cx-link" onClick={() => select({ kind: 'machine', id: machine })}>
              {machineName}
            </button>{' '}
            · partition <code>{kind.partition}</code>
          </>
        }
      />
      {!kinds.editable && <div className="cx-sheet__note cx-sheet__note--warn">{kinds.reason}</div>}
      <section className="cx-sheet__section">
        <h3 className="cx-sheet__h">A job gets</h3>
        {share ? (
          <>
            <div className="cx-kind-size">
              <SizeTile value="1" unit="GPU" note="to start with" />
              <SizeTile value={String(share.cpus)} unit="CPUs" note="per GPU" />
              <SizeTile value={memoryWords(share.memory)} unit="" note="per GPU" />
            </div>
            <div className="cx-kind-step">
              <span>A task may ask for up to</span>
              <Stepper
                value={kind.max_gpus}
                min={1}
                max={kind.node_gpus}
                label="Most GPUs of one job"
                onChange={(n) => setKind({ ...kind, ...gpuLimits(kind, n) })}
              />
              <span>
                of a node's {kind.node_gpus} GPUs
                {kind.max_gpus > 1 ? `, with ${share.cpus * kind.max_gpus} CPUs` : ''}.
              </span>
            </div>
          </>
        ) : (
          <>
            <div className="cx-kind-step">
              <Stepper
                value={kind.node_cpus}
                min={1}
                max={4096}
                label="CPUs of one job"
                onChange={(n) => setKind(resized(kind, n, kind.node_memory_mib))}
              />
              <span>CPUs and</span>
              <TextInput
                className="cx-kind-num"
                inputMode="numeric"
                aria-label="Memory of one job in GiB"
                value={gib}
                onChange={(e) => setGib(e.target.value.replace(/\D/g, ''))}
              />
              <span>GiB of memory.</span>
            </div>
            <div className="cx-sheet__note">Every job starts with all of it; a task may ask for less, never for more.</div>
          </>
        )}
        <div className="cx-kind-grid cx-kind-grid--2">
          <Field label="Time to start with" hint={startMin !== null ? timeWords(startMin) : undefined}>
            {(id) => <TextInput id={id} value={start} placeholder="01:00:00" onChange={(e) => setStart(e.target.value.trim())} />}
          </Field>
          <Field label="At most" hint={mostMin !== null ? timeWords(mostMin) : undefined}>
            {(id) => <TextInput id={id} value={most} placeholder="08:00:00" onChange={(e) => setMost(e.target.value.trim())} />}
          </Field>
        </div>
      </section>

      <section className="cx-sheet__section">
        <h3 className="cx-sheet__h">Where</h3>
        <div className="cx-sheet__note">The environments whose jobs may be of this kind. Everyone who may use the environment may submit it.</div>
        <div className="cx-kind-units">
          {kinds.units.map((u) => (
            <Checkbox
              key={u}
              label={nameOf(m, u)}
              checked={kind.units.includes(u)}
              onChange={(yes) =>
                setKind({
                  ...kind,
                  units: yes ? [...kind.units, u] : kind.units.filter((x) => x !== u),
                })
              }
            />
          ))}
        </div>
        {bare.length > 0 && (
          <div className="cx-sheet__note cx-sheet__note--warn">
            Without a job kind, so their jobs are refused: {bare.map((u) => nameOf(m, u)).join(', ')}.
          </div>
        )}
      </section>

      <section className="cx-sheet__section">
        <h3 className="cx-sheet__h">On {machineName}</h3>
        <Checkbox
          label={
            <>
              <Boxes size={12} /> The shared job runs as this kind
            </>
          }
          checked={shared}
          onChange={setShared}
        />
        <div className="cx-sheet__note">
          {shared
            ? `One kind per machine: the shared job of an environment starts only where ${name} is placed. Elsewhere tasks submit their own jobs.`
            : kinds.shared && kinds.shared !== name
              ? `The shared job runs as ${kinds.shared}.`
              : 'No kind runs the shared job now: tasks submit their own jobs.'}
        </div>
        <Checkbox label="The default: a job that names no kind is of this one" checked={isDefault} onChange={setIsDefault} />
        <div className="cx-kind-step">
          <span>One task holds at most</span>
          <Stepper
            value={kind.job_limit ?? 0}
            min={0}
            max={16}
            label="Jobs of this kind one task may hold"
            onChange={(n) => setKind({ ...kind, job_limit: n || null })}
            zero="the machine's limit"
          />
          <span>{kind.job_limit ? `job${kind.job_limit === 1 ? '' : 's'} of this kind at a time.` : 'of its own jobs of this kind.'}</span>
        </div>
        <div className="cx-kind-step">
          <span>All tasks together run at most</span>
          <TextInput
            className="cx-kind-num"
            inputMode="numeric"
            aria-label="Jobs of the machine at once"
            value={maxJobs}
            onChange={(e) => setMaxJobs(e.target.value.replace(/\D/g, ''))}
          />
          <span>
            jobs on {machineName} at once, of all kinds
            {active ? ` (${active} of this kind now)` : ''}.
          </span>
        </div>
      </section>

      <section className="cx-sheet__section">
        <h3 className="cx-sheet__h">Billing</h3>
        <div className="cx-kind-grid cx-kind-grid--2">
          <Field label="Account" hint={kind.account ? undefined : 'your default at the site'}>
            {(id) => (
              <TextInput
                id={id}
                value={kind.account}
                placeholder="site default"
                onChange={(e) => setKind({ ...kind, account: e.target.value.trim() })}
              />
            )}
          </Field>
          <Field label="QoS" hint={kind.qos ? undefined : 'your default at the site'}>
            {(id) => (
              <TextInput id={id} value={kind.qos} placeholder="site default" onChange={(e) => setKind({ ...kind, qos: e.target.value.trim() })} />
            )}
          </Field>
        </div>
      </section>

      <section className="cx-sheet__section">
        <h3 className="cx-sheet__h">What Slurm gets</h3>
        {line ? (
          <pre className="cx-kind-line">sbatch {line.join(' ')}</pre>
        ) : (
          <div className="cx-sheet__note">
            {on ? 'The gateway renders it once the kind is saved.' : 'Place it on an environment to see the line.'}
          </div>
        )}
        {changed && line && <div className="cx-sheet__note">As saved; it changes with Save.</div>}
      </section>

      {problems.map((text) => (
        <div key={text} className="cx-sheet__note cx-sheet__note--warn">
          {text}
        </div>
      ))}
      <div className="cx-sheet__row">
        <Button
          size="sm"
          variant="primary"
          disabled={!changed || problems.length > 0 || saving.busy || !kinds.editable}
          onClick={() => void saving.run(() => saveJobKinds(machine, body))}
        >
          <Check size={13} /> Save
        </Button>
        <Button size="sm" variant="danger" disabled={saving.busy || !kinds.editable} onClick={() => void remove()}>
          <Trash2 size={13} /> Remove
        </Button>
        {saving.busy && <Spinner />}
      </div>
      <ErrorText error={saving.error} />
    </>
  );
}

function SizeTile({ value, unit, note }: { value: string; unit: string; note: string }) {
  return (
    <div className="cx-kind-tile">
      <span className="cx-kind-tile__value">
        {value} {unit && <small>{unit}</small>}
      </span>
      <span className="cx-kind-tile__note">{note}</span>
    </div>
  );
}

function Stepper({
  value,
  min,
  max,
  label,
  zero,
  onChange,
}: {
  value: number;
  min: number;
  max: number;
  label: string;
  zero?: string;
  onChange: (n: number) => void;
}) {
  const set = (n: number) => onChange(Math.max(min, Math.min(max, n)));
  return (
    <span className="cx-stepper" role="group" aria-label={label}>
      <button type="button" aria-label="less" disabled={value <= min} onClick={() => set(value - 1)}>
        −
      </button>
      <output aria-live="polite">{value === 0 && zero ? zero : value}</output>
      <button type="button" aria-label="more" disabled={value >= max} onClick={() => set(value + 1)}>
        +
      </button>
    </span>
  );
}

/** The machine's job kinds in its sheet: each one, how busy the machine's budget is. */
export function MachineKinds({ machine, m }: { machine: string; m: Model }) {
  const select = useCompute((s) => s.select);
  const kinds = (m.topology.job_kinds ?? []).find((k) => k.machine === machine);
  if (!kinds) return null;
  const active = m.topology.jobs.filter((j) => j.state !== 'terminal' && (m.units[j.unit]?.parent ?? j.unit) === machine).length;
  const bare = without(kinds);
  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">Job kinds</h3>
      {kinds.kinds.length ? (
        <>
          <div className="cx-sheet__list">
            {kinds.kinds.map((kind) => (
              <button
                key={kind.name}
                type="button"
                className="cx-sheet__unit"
                style={{ ['--cx-unit' as string]: kindColour(kind.name) }}
                onClick={() =>
                  select({
                    kind: 'job-kind',
                    id: `${machine}/${kind.name}`,
                    machine,
                    name: kind.name,
                  })
                }
              >
                <span className="cx-sheet__swatch" />
                {kind.name}
                <span className="cx-sheet__state">
                  {sizeWords(kind)} · {kind.units.length ? kind.units.map((u) => nameOf(m, u)).join(', ') : 'placed nowhere'}
                </span>
              </button>
            ))}
          </div>
          <div className="cx-budget" title={`${active} of at most ${kinds.max_jobs} jobs`}>
            <span className="cx-budget__bar" aria-hidden>
              <span
                style={{
                  width: `${Math.min(100, Math.round((active / kinds.max_jobs) * 100))}%`,
                }}
              />
            </span>
            {active} of {kinds.max_jobs} jobs at once
          </div>
          {bare.length > 0 && (
            <div className="cx-sheet__note cx-sheet__note--warn">
              Without a job kind, so their jobs are refused: {bare.map((u) => nameOf(m, u)).join(', ')}.
            </div>
          )}
        </>
      ) : (
        <div className="cx-sheet__note">
          None yet: every job gets the one size of the Slurm settings below. Drag a job kind from the shelf onto an environment to give it a partition
          and a size of its own.
        </div>
      )}
    </section>
  );
}
