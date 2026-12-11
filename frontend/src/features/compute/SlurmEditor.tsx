/**
 * "Where containers run" of a machine: on its login host, or in Slurm jobs. Slurm's settings are
 * grouped controls over the machine's own file; what the gateway would refuse is refused here,
 * at the control. Below them: what must be true before jobs work, and the preview.
 */
import { Boxes, CheckCircle2, ChevronDown, CircleHelp, Info, Plus, Server, Trash2, XCircle } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { Button, ErrorText, Field, Select, Spinner, TextInput } from '../../ui';
import { useBridge } from '../bridge/store';
import { Choices, Group, Stepper } from './controls';
import { NodeGraphic } from './NodeGraphic';
import {
  formatTime,
  MAPPING,
  mappedText,
  mappingBlock,
  memoryWords,
  MODES,
  MULTI_MODES,
  optionsOf,
  parseMemory,
  parseTime,
  problems,
  refusal,
  rowProblem,
  rowsOf,
  timeWords,
  type MappingKey,
  type Row,
  type Settings,
  type SlurmConfig,
  type Stage,
} from './slurm';
import { loadSlurm, saveSlurm } from './store';
import type { Unit } from './derive';
import { loadedModule, withModule } from './status';
import { EditConfig, SearchApptainer, Warning } from './Warning';
import { WhatIf } from './WhatIf';

/** The settings with the option rows beside them; partition and time have controls of their own. */
interface Draft {
  settings: Settings;
  partition: string;
  time: string;
  sbatch: Row[];
  srun: Row[];
}

const SITE_KEYS = ['partition', 'time'];

function draftOf(settings: Settings): Draft {
  const rows = rowsOf(settings.sbatch.options);
  return {
    settings,
    partition: rows.find((r) => r.key === 'partition')?.value ?? '',
    time: rows.find((r) => r.key === 'time')?.value ?? '',
    sbatch: rows.filter((r) => !SITE_KEYS.includes(r.key)),
    srun: rowsOf(settings.srun.options),
  };
}

const siteRows = (d: Draft): Row[] => [
  ...(d.partition.trim() ? [{ key: 'partition', value: d.partition.trim() }] : []),
  ...(d.time.trim() ? [{ key: 'time', value: d.time.trim() }] : []),
  ...d.sbatch,
];

const settingsOf = (d: Draft): Settings => ({
  ...d.settings,
  // A line that is still empty is not one yet.
  bundle: { ...d.settings.bundle, provision_env: d.settings.bundle.provision_env.filter((l) => l.trim()) },
  sbatch: { ...d.settings.sbatch, options: optionsOf(siteRows(d)) },
  srun: { ...d.settings.srun, options: optionsOf(d.srun) },
});

const OPEN = {
  initial: { height: 0, opacity: 0 },
  animate: { height: 'auto', opacity: 1 },
  exit: { height: 0, opacity: 0 },
  transition: { duration: 0.28, ease: [0.22, 1, 0.36, 1] },
} as const;

/** `setup` is a new object for every request to show the setup lines. */
export function SlurmEditor({ machine, name, unit, setup = null }: { machine: string; name: string; unit?: Unit; setup?: object | null }) {
  const revision = useBridge((s) => s.revision);
  const [config, setConfig] = useState<SlurmConfig | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  // What the file had when it was last read: unsaved changes are measured against it.
  const read = useRef<SlurmConfig | null>(null);
  const take = (next: SlurmConfig) => {
    read.current = next;
    setConfig(next);
    setDraft(draftOf(next.settings));
  };
  useEffect(() => {
    let current = true;
    loadSlurm(machine).then(
      (next) => {
        if (!current) return;
        const old = read.current;
        read.current = next;
        setConfig(next);
        setDraft((d) => (d && old && !same(settingsOf(d), old.settings) ? d : draftOf(next.settings)));
      },
      (e: unknown) => current && setError(e),
    );
    return () => {
      current = false;
    };
  }, [machine, revision]);

  const settings = useMemo(() => (draft ? settingsOf(draft) : null), [draft]);
  if (!config || !draft || !settings) return error ? <ErrorText error={error} /> : <Spinner />;

  const before = config.settings;
  const dirty = !same(settings, before);
  const wrong = settings.jobs ? problems(settings, { sbatch: siteRows(draft), srun: draft.srun }) : [];
  const off = !config.editable || saving;
  const change = (next: Partial<Draft>) => {
    setSaved(false);
    setError(null);
    setDraft((d) => (d ? { ...d, ...next } : d));
  };
  const set = (next: Partial<Settings>) => change({ settings: { ...draft.settings, ...next } });

  function where(jobs: boolean) {
    if (!draft) return;
    const next: Partial<Draft> = { settings: { ...draft.settings, jobs } };
    // A first Slurm set-up starts with what nearly every site wants.
    if (jobs && !before.jobs && !siteRows(draft).length) {
      next.time = '01:00:00';
      next.sbatch = [{ key: 'ntasks-per-node', value: '1' }];
    }
    change(next);
  }

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const next = await saveSlurm(machine, name, settings!);
      if (!next) return;
      take(next);
      setSaved(true);
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="cx-slurm">
      <Choices
        label="Where containers run"
        disabled={off}
        value={settings.jobs ? 'jobs' : 'login'}
        onChange={(v) => where(v === 'jobs')}
        items={[
          {
            value: 'login',
            icon: <Server size={14} />,
            label: 'On the login host',
            text: 'One container, started at login, as on any machine.',
          },
          {
            value: 'jobs',
            icon: <Boxes size={14} />,
            label: 'In Slurm jobs',
            text: 'A shared job for all tasks, and private jobs the tasks submit.',
          },
        ]}
      />
      {!config.editable &&
        (unit?.own_file ? (
          <Warning what="These settings cannot be changed here." why={config.reason ?? ''} machine={machine} />
        ) : (
          <div className="cx-sheet__note">{config.reason}</div>
        ))}
      {settings.jobs && !before.jobs && <Readiness config={config} />}
      {settings.jobs && before.jobs && (
        <div className="cx-slurm__preview">
          <h3 className="cx-sheet__h">What Slurm gets</h3>
          <div className="cx-sheet__note">
            {dirty
              ? 'Try a request. This is the saved configuration; save to see your changes here.'
              : 'Try a request: the gateway renders what sbatch and srun would get.'}
          </div>
          <WhatIf unit={machine} settings={before} version={config} />
        </div>
      )}
      <AnimatePresence initial={false}>
        {settings.jobs && (
          <motion.div key="slurm" className="cx-slurm__body" {...OPEN}>
            <Site draft={draft} change={change} set={set} off={off} />
            <Node draft={draft} set={set} off={off} />
            <Policy draft={draft} set={set} off={off} />
            <Group
              title="Private jobs"
              text="Each task may submit jobs of its own, next to the shared one. The limit holds for every unit of this machine."
            >
              <div className="cx-whatif__line">
                <span className="cx-whatif__name">Per task</span>
                <Stepper
                  label="Private jobs per task"
                  value={settings.job_limit}
                  min={0}
                  max={16}
                  disabled={off}
                  onChange={(n) => set({ job_limit: n ?? 1 })}
                />
                <span className="cx-sheet__note">
                  {settings.job_limit === 0 ? 'Only the shared job.' : `${settings.job_limit} at a time, on top of the shared job.`}
                </span>
              </div>
            </Group>
            <Bundle draft={draft} set={set} off={off} />
            <Advanced draft={draft} change={change} set={set} off={off} />
          </motion.div>
        )}
        {!settings.jobs && before.jobs && (
          <motion.div key="login" {...OPEN}>
            <div className="cx-sheet__note">
              Saving takes the [slurm] tables (partition, account, time limit, options) out of {config.file}. The node, the request policy
              and the bundle stay for later.
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      <Setup draft={draft} set={set} off={off} show={setup} unit={unit} />
      <AnimatePresence initial={false}>
        {dirty && config.editable && (
          <motion.div key="save" className="cx-slurm__save" {...OPEN}>
            {wrong.length > 0 && (
              <ul className="cx-slurm__wrong">
                {wrong.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            )}
            <div className="cx-sheet__row cx-sheet__row--end">
              <span className="cx-slurm__unsaved">Not saved yet</span>
              <Button size="sm" disabled={saving} onClick={() => change(draftOf(before))}>
                Discard
              </Button>
              <Button size="sm" variant="primary" disabled={saving || wrong.length > 0} onClick={() => void save()}>
                {saving ? 'Saving…' : 'Save'}
              </Button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      {saved && !dirty && <div className="cx-sheet__note cx-slurm__saved">Saved to {config.file}; the gateway runs with it.</div>}
      <ErrorText error={error ? refusal(error).message : null} />
      {settings.jobs && before.jobs && <Readiness config={config} />}
    </div>
  );
}

/** Whether the edited settings are what the file's settings would be, written by the editor. */
const same = (edited: Settings, file: Settings) => JSON.stringify(edited) === JSON.stringify(settingsOf(draftOf(file)));

type Part = { draft: Draft; set: (next: Partial<Settings>) => void; off: boolean };
type RowPart = Part & { change: (next: Partial<Draft>) => void };

function Site({ draft, change, set, off }: RowPart) {
  const { settings } = draft;
  return (
    <Group title="Site" text="What your cluster wants of every job.">
      <div className="cx-grid2">
        <Field label="Partition" hint="Empty: the site's default queue.">
          {(id) => (
            <TextInput
              id={id}
              value={draft.partition}
              placeholder="default"
              disabled={off}
              onChange={(e) => change({ partition: e.target.value })}
            />
          )}
        </Field>
        <Field label="Account" hint="The project the hours are billed to.">
          {(id) => (
            <TextInput
              id={id}
              value={settings.sbatch.account}
              placeholder="none"
              disabled={off}
              onChange={(e) => set({ sbatch: { ...settings.sbatch, account: e.target.value.replace(/\s/g, '') } })}
            />
          )}
        </Field>
      </div>
      <Duration text={draft.time} disabled={off} onChange={(time) => change({ time })} />
      <Field
        label="More sbatch options"
        hint="For example qos, constraint or ntasks-per-node. An empty value is a plain flag; the same option twice gives both values."
      >
        <Rows
          rows={draft.sbatch}
          stage={settings.sbatch}
          list={['ntasks-per-node', 'qos', 'constraint', 'job-name', 'exclude', 'nodelist', 'reservation', 'mail-type', 'signal', 'gres']}
          disabled={off}
          onChange={(sbatch) => change({ sbatch })}
        />
      </Field>
    </Group>
  );
}

const TIMES = [
  { minutes: 30, label: '30 min' },
  { minutes: 60, label: '1 h' },
  { minutes: 240, label: '4 h' },
  { minutes: 720, label: '12 h' },
  { minutes: 1440, label: '1 day' },
  { minutes: 2880, label: '2 days' },
];

/** The time limit as days, hours and minutes, with the usual ones to click. */
function Duration({ text, onChange, disabled }: { text: string; onChange: (text: string) => void; disabled: boolean }) {
  const minutes = text ? parseTime(text) : null;
  const odd = text !== '' && minutes === null;
  const set = (m: number) => onChange(m > 0 ? formatTime(m) : '');
  const part = (label: string, value: number, size: number) => (
    <label className="cx-duration__part">
      <input
        inputMode="numeric"
        aria-label={`Time limit: ${label}`}
        value={minutes === null ? '' : value}
        placeholder="–"
        disabled={disabled}
        onChange={(e) => {
          const n = Number(e.target.value.replace(/\D/g, '') || 0);
          set((minutes ?? 0) + (n - value) * size);
        }}
      />
      {label}
    </label>
  );
  const at = minutes ?? 0;
  return (
    <div className="cx-duration" role="group" aria-label="Time limit">
      <span className="ad-field__label">Time limit</span>
      <span className="cx-duration__parts">
        {part('days', Math.floor(at / 1440), 1440)}
        {part('h', Math.floor((at % 1440) / 60), 60)}
        {part('min', at % 60, 1)}
      </span>
      <span className="cx-duration__presets">
        {TIMES.map((t) => (
          <button
            key={t.minutes}
            type="button"
            className={minutes === t.minutes ? 'cx-chip cx-chip--on' : 'cx-chip'}
            disabled={disabled}
            onClick={() => set(t.minutes)}
          >
            {t.label}
          </button>
        ))}
      </span>
      <span className="ad-field__hint">
        {odd ? (
          <>
            The file has <code>{text}</code>; choosing a time replaces it.
          </>
        ) : minutes ? (
          <>
            Slurm ends the job after {timeWords(minutes)} (<code>--time={text}</code>).
          </>
        ) : (
          'None: the partition’s default limit.'
        )}
      </span>
    </div>
  );
}

/** Option rows with the problem of each under it. */
function Rows({
  rows,
  stage,
  list,
  disabled,
  onChange,
}: {
  rows: Row[];
  stage: Stage;
  list: string[];
  disabled: boolean;
  onChange: (rows: Row[]) => void;
}) {
  const names = useId();
  const put = (i: number, next: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...next } : r)));
  return (
    <div className="cx-rows">
      <datalist id={names}>
        {list.map((n) => (
          <option key={n} value={n} />
        ))}
      </datalist>
      {rows.map((row, i) => {
        const problem = rowProblem(row, stage);
        return (
          <div key={i} className={`cx-rows__row${problem ? ' cx-rows__row--wrong' : ''}`}>
            <span className="cx-rows__dash">--</span>
            <TextInput
              aria-label={`Option ${i + 1}`}
              list={names}
              value={row.key}
              placeholder="option"
              disabled={disabled}
              onChange={(e) => put(i, { key: e.target.value.trim() })}
            />
            <span className="cx-rows__dash">=</span>
            <TextInput
              aria-label={`Value of ${row.key || 'option'}`}
              value={row.value}
              placeholder="flag"
              disabled={disabled}
              onChange={(e) => put(i, { value: e.target.value })}
            />
            <button
              type="button"
              className="cx-icon-btn"
              aria-label={`Remove ${row.key || 'option'}`}
              disabled={disabled}
              onClick={() => onChange(rows.filter((_, j) => j !== i))}
            >
              <Trash2 size={13} />
            </button>
            {problem && <span className="cx-rows__problem">{problem}</span>}
          </div>
        );
      })}
      <button
        type="button"
        className="cx-link cx-rows__add"
        disabled={disabled}
        onClick={() => onChange([...rows, { key: '', value: '' }])}
      >
        <Plus size={12} /> Add an option
      </button>
    </div>
  );
}

function Node({ draft, set, off }: Part) {
  const { node, allocation } = draft.settings;
  const put = (next: Partial<typeof node>) => set({ node: { ...node, ...next } });
  const memory = node.memory ? parseMemory(node.memory) : null;
  return (
    <Group
      title="One compute node"
      text="What Slurm can give out per node (scontrol show node). Requests are measured against it and fill it in the picture above."
    >
      <div className="cx-node-edit">
        <NodeGraphic node={node} plan={null} />
        <div className="cx-node-edit__fields">
          <div className="cx-whatif__line">
            <span className="cx-whatif__name">GPUs</span>
            <Stepper
              label="GPUs of a node"
              value={node.gpus}
              max={64}
              start={4}
              unset="none"
              disabled={off}
              onChange={(gpus) => put({ gpus })}
            />
          </div>
          <div className="cx-whatif__line">
            <span className="cx-whatif__name">CPUs</span>
            <Stepper
              label="CPUs of a node"
              value={node.cpus}
              start={64}
              unset="not set"
              disabled={off}
              onChange={(cpus) => put({ cpus })}
            />
          </div>
          <div className="cx-whatif__line">
            <span className="cx-whatif__name">Memory</span>
            <TextInput
              aria-label="Memory of a node"
              value={node.memory}
              placeholder="384G"
              disabled={off}
              onChange={(e) => put({ memory: e.target.value.replace(/\s/g, '') })}
            />
            <span className="cx-sheet__note">{node.memory ? (memory === null ? 'like 384G or 378000M' : memoryWords(memory)) : ''}</span>
          </div>
          {!node.gpus && (
            <div className="cx-whatif__line">
              <span className="cx-whatif__name" title="For nodes without GPUs: a CPU share is measured against it">
                Default CPUs
              </span>
              <Stepper
                label="Default CPUs"
                value={allocation.default_cpus}
                start={node.cpus ?? 32}
                unset="node’s"
                disabled={off}
                onChange={(n) => set({ allocation: { ...allocation, default_cpus: n } })}
              />
            </div>
          )}
        </div>
      </div>
    </Group>
  );
}

function Policy({ draft, set, off }: Part) {
  const { allocation } = draft.settings;
  const put = (next: Partial<typeof allocation>) => set({ allocation: { ...allocation, ...next } });
  return (
    <Group
      title="What a job asks for"
      text="A job without wishes of its own gets this. A request of yours or of a task can ask for more or less."
    >
      <span className="ad-field__label">On one node</span>
      <Choices
        label="Single-node mode"
        items={MODES}
        value={allocation.single_node ?? 'gpu-proportional'}
        disabled={off}
        onChange={(single_node) => put({ single_node })}
      />
      <span className="ad-field__label">On several nodes</span>
      <span className="cx-sheet__note">
        computeMCP previews jobs on several nodes but cannot run them yet; these two settings wait for it.
      </span>
      <Choices
        label="Multi-node mode"
        items={MULTI_MODES}
        value={allocation.multi_node ?? 'full'}
        disabled={off}
        onChange={(m) => put({ multi_node: m as 'full' | 'exclusive' })}
      />
      <div className="cx-whatif__line">
        <span className="cx-whatif__name">Most nodes per job</span>
        <Stepper
          label="Most nodes per job"
          value={allocation.max_nodes}
          start={2}
          unset="no limit"
          disabled={off}
          onChange={(max_nodes) => put({ max_nodes })}
        />
      </div>
    </Group>
  );
}

function Bundle({ draft, set, off }: Part) {
  const { bundle } = draft.settings;
  return (
    <Group
      title="On the cluster"
      text="The gateway copies a small helper there; it submits the jobs and starts the containers on the compute nodes."
    >
      <Field
        label="Deploy directory"
        hint="On storage that login and compute nodes share, for example under /scratch. Empty: <storage root>/bundle."
      >
        {(id) => (
          <TextInput
            id={id}
            value={bundle.deploy_dir}
            placeholder="<storage root>/bundle"
            disabled={off}
            onChange={(e) => set({ bundle: { ...bundle, deploy_dir: e.target.value.trim() } })}
          />
        )}
      </Field>
    </Group>
  );
}

/** Shell lines before the container runtime is used, on every machine the gateway sets up. */
function Setup({ draft, set, off, show, unit }: Part & { show: object | null; unit?: Unit }) {
  const { bundle, jobs } = draft.settings;
  const apptainer = unit?.runtime === 'apptainer';
  const module = loadedModule(bundle.provision_env);
  const versions = (unit?.apptainer?.modules ?? []).filter((m) => m !== 'apptainer');
  const change = (provision_env: string[]) => set({ bundle: { ...bundle, provision_env } });
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!show) return;
    // After the sheet came in.
    const timer = setTimeout(() => {
      box.current?.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
      box.current?.querySelector<HTMLElement>('input, button')?.focus({ preventScroll: true });
    }, 250);
    return () => clearTimeout(timer);
  }, [show]);
  return (
    <div ref={box} className={show ? 'cx-setup cx-setup--shown' : 'cx-setup'}>
      <Group
        title="Setup lines"
        text={
          <>
            Commands that run on {jobs ? 'the cluster' : 'the host'} before the container runtime is used.{' '}
            {apptainer && 'The dashboard looks for Apptainer there and fills them in when it needs some. '}They count from the next connect.
          </>
        }
      >
        <Lines value={bundle.provision_env} disabled={off} onChange={change} />
        {module && (versions.length > 1 || (versions.length === 1 && versions[0] !== module)) && (
          <Field label="Apptainer version">
            {(id) => (
              <Select
                id={id}
                value={module}
                disabled={off}
                options={[
                  { value: 'apptainer', label: "the site's default" },
                  ...[...new Set([...versions, ...(module === 'apptainer' ? [] : [module])])].map((v) => ({ value: v, label: v })),
                ]}
                onChange={(e) => change(withModule(bundle.provision_env, e.target.value))}
              />
            )}
          </Field>
        )}
        {apptainer && !bundle.provision_env.length && <SearchApptainer machine={unit} label="Find Apptainer on the host" />}
      </Group>
    </div>
  );
}

function Lines({ value, disabled, onChange }: { value: string[]; disabled: boolean; onChange: (value: string[]) => void }) {
  return (
    <div className="cx-rows">
      {value.map((line, i) => (
        <div key={i} className="cx-rows__row cx-rows__row--line">
          <TextInput
            aria-label={`Setup line ${i + 1}`}
            value={line}
            placeholder="a shell command"
            disabled={disabled}
            onChange={(e) => onChange(value.map((l, j) => (j === i ? e.target.value : l)))}
          />
          <button
            type="button"
            className="cx-icon-btn"
            aria-label={`Remove setup line ${i + 1}`}
            disabled={disabled}
            onClick={() => onChange(value.filter((_, j) => j !== i))}
          >
            <Trash2 size={13} />
          </button>
        </div>
      ))}
      <button
        type="button"
        className="cx-link cx-rows__add"
        disabled={disabled}
        onClick={() => onChange([...value, ''])}
      >
        <Plus size={12} /> Add a line
      </button>
    </div>
  );
}

/** How calculated values reach sbatch and srun, and the srun options: rarely needed. */
function Advanced({ draft, change, set, off }: RowPart) {
  const [open, setOpen] = useState(false);
  const { settings } = draft;
  const count = Object.keys(settings.sbatch.mapping).length + Object.keys(settings.srun.mapping).length + draft.srun.length;
  return (
    <div className="cx-advanced">
      <button type="button" className="cx-advanced__toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronDown size={14} className={open ? 'cx-advanced__chevron cx-advanced__chevron--open' : 'cx-advanced__chevron'} />
        Advanced: how values reach sbatch and srun
        {count > 0 && <span className="cx-advanced__count">{count} set</span>}
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div className="cx-advanced__body" {...OPEN}>
            <MapTable stage="sbatch" settings={settings} rows={siteRows(draft)} set={set} off={off} />
            <MapTable stage="srun" settings={settings} rows={draft.srun} set={set} off={off} />
            <Field label="srun options" hint="For the step inside the job, for example cpu-bind or gpu-bind.">
              <Rows
                rows={draft.srun}
                stage={settings.srun}
                list={['cpu-bind', 'gpu-bind', 'ntasks-per-node', 'mpi', 'distribution']}
                disabled={off}
                onChange={(srun) => change({ srun })}
              />
            </Field>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function MapTable({
  stage,
  settings,
  rows,
  set,
  off,
}: {
  stage: 'sbatch' | 'srun';
  settings: Settings;
  rows: Row[];
  set: (next: Partial<Settings>) => void;
  off: boolean;
}) {
  const mapping = settings[stage].mapping;
  const put = (key: MappingKey, value: string) => {
    const next = { ...mapping };
    if (value) next[key] = value;
    else delete next[key];
    set(stage === 'sbatch' ? { sbatch: { ...settings.sbatch, mapping: next } } : { srun: { ...settings.srun, mapping: next } });
  };
  return (
    <div className="cx-map">
      <div className="cx-map__title">{stage === 'sbatch' ? 'To sbatch (the job)' : 'To srun (the step inside it)'}</div>
      {MAPPING.map((m) => {
        const block = mappingBlock(m.key, rows);
        const value = mapping[m.key] ?? '';
        const options = [
          { value: '', label: stage === 'sbatch' ? `default: ${m.fallback}` : 'not passed' },
          ...m.values.map((v) => ({ value: v, label: mappedText(m.key, v) })),
        ];
        return (
          <div key={m.key} className="cx-map__row">
            <span className="cx-map__field">{m.label}</span>
            <Select
              aria-label={`${stage}: ${m.label}`}
              options={options}
              value={value}
              disabled={off || (!!block && !value)}
              onChange={(e) => put(m.key, e.target.value)}
            />
            {block && <span className="cx-map__block">{block}</span>}
          </div>
        );
      })}
    </div>
  );
}

const CHECK_ICONS: Record<SlurmConfig['checks'][number]['state'], ReactNode> = {
  ok: <CheckCircle2 size={14} />,
  missing: <XCircle size={14} />,
  unknown: <CircleHelp size={14} />,
  info: <Info size={14} />,
};

/** What must be true before jobs work; "cannot be checked from here" where it cannot. */
function Readiness({ config }: { config: SlurmConfig }) {
  return (
    <div className="cx-ready">
      <h3 className="cx-sheet__h">Before jobs work</h3>
      <ul>
        {config.checks.map((check, i) => (
          <motion.li
            key={check.id}
            className={`cx-ready__item cx-ready__item--${check.state}`}
            initial={{ opacity: 0, x: -8 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ delay: i * 0.05 }}
          >
            {CHECK_ICONS[check.state]}
            <span>
              <span className="cx-ready__label">{check.label}</span>
              {check.detail && <span className="cx-ready__detail">{check.detail}</span>}
              {check.state === 'missing' && check.id !== 'gateway' && (
                <EditConfig machine={config.machine} table={`targets.${config.machine}.bundle`} />
              )}
            </span>
          </motion.li>
        ))}
      </ul>
    </div>
  );
}
