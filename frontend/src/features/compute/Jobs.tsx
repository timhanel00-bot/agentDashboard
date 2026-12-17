/**
 * Slurm jobs: the lane of tiles in a unit's module (the shared job in the unit's colour, a
 * private one in its task's), the sheet of one job, and starting and steering them from the unit.
 */
import { Bot, Boxes, CircleHelp, LogIn, Play, Plus, X } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { useEffect, useMemo, useState } from 'react';
import { Button, ErrorText, Field, Select, Spinner, TextInput, confirmAction } from '../../ui';
import { unitColour } from '../bridge/units';
import type { Model, Unit } from './derive';
import { LANE_TILES } from './layout';
import { optionsText } from './JobPresets';
import {
  cleanRequest,
  jobState,
  memoryWords,
  parseMemory,
  refusal,
  taskColour,
  UNKNOWN_TEXT,
  type Job,
  type Request,
  type SlurmConfig,
} from './slurm';
import { cancelJob, loadSlurm, openLogin, startSharedJob, useCompute, useNow } from './store';
import { MULTI_NODE, WhatIf } from './WhatIf';

const active = (job: Job) => job.state !== 'terminal';

/** The unit's jobs: the shared one first, then the private ones, newest last. */
export function jobsOf(jobs: Job[], unit: string): Job[] {
  return jobs
    .filter((j) => j.unit === unit)
    .sort((a, b) => Number(b.kind === 'shared') - Number(a.kind === 'shared') || (a.created ?? '').localeCompare(b.created ?? ''));
}

const who = (job: Job) => (job.kind === 'shared' ? 'shared' : job.task_name || 'a client');
const colourOf = (job: Job) => (job.kind === 'shared' ? 'var(--cx-unit)' : taskColour(job.task));

export function JobLane({ unit }: { unit: Unit }) {
  const all = useCompute((s) => s.topology?.jobs);
  const select = useCompute((s) => s.select);
  const selection = useCompute((s) => s.selection);
  const now = useNow();
  const jobs = useMemo(() => jobsOf(all ?? [], unit.id), [all, unit.id]);
  const shared = jobs.some((j) => j.kind === 'shared' && active(j));
  const room = LANE_TILES - (shared ? 0 : 1);
  const shown = jobs.slice(0, jobs.length > room ? room - 1 : room);
  const rest = jobs.length - shown.length;
  return (
    <div className="cx-lane" aria-label={`Jobs of ${unit.name}`}>
      <AnimatePresence initial={false}>
        {shown.map((job) => {
          const state = jobState(job, now);
          return (
            <motion.button
              key={job.id}
              layout
              type="button"
              className={`cx-job cx-job--${state.tone}${selection?.kind === 'job' && selection.id === job.id ? ' cx-job--selected' : ''}`}
              style={{ ['--cx-job' as string]: colourOf(job) }}
              title={`${job.kind === 'shared' ? 'Shared job' : `Private job of ${who(job)}`}: ${state.text}${job.slurm_id ? ` (Slurm ${job.slurm_id})` : ''}`}
              initial={{ opacity: 0, scale: 0.7, y: 10 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.7 }}
              transition={{ type: 'spring', stiffness: 420, damping: 30 }}
              onClick={() => select({ kind: 'job', id: job.id })}
            >
              {state.tone === 'warn' ? <CircleHelp size={11} /> : job.kind === 'shared' ? <Boxes size={11} /> : <Bot size={11} />}
              <span className="cx-job__name">{who(job)}</span>
              <span className="cx-job__state">{shortState(job, state.text)}</span>
            </motion.button>
          );
        })}
      </AnimatePresence>
      {rest > 0 && (
        <button
          type="button"
          className="cx-job cx-job--rest"
          title={`${rest} more: open the panel`}
          onClick={() => select({ kind: 'unit', id: unit.id })}
        >
          +{rest}
        </button>
      )}
      {!shared && (
        <button
          type="button"
          className="cx-lane__add"
          aria-label={`Start the shared job of ${unit.name}`}
          title="No shared job runs. Choose its size in the panel and start it."
          onClick={() => select({ kind: 'unit', id: unit.id })}
        >
          <Plus size={12} /> shared job
        </button>
      )}
    </div>
  );
}

/** "12 min" for a running tile, "queued", "?" … */
function shortState(job: Job, text: string): string {
  if (job.state === 'ready') return text.replace(/^running · /, '');
  if (job.state === 'pending') return 'queued';
  if (job.state === 'submission_unknown') return 'unknown';
  if (job.state === 'terminal') return 'ended';
  return text.split(' ')[0];
}

const REQUEST_WORDS: Record<string, (v: number | string) => string> = {
  nodes: (v) => `${v} nodes`,
  'gpus-per-node': (v) => `${v} GPU${Number(v) === 1 ? '' : 's'} per node`,
  'cpus-per-node': (v) => `${v} CPUs per node`,
  'mem-per-node': (v) => `${memoryWords(parseMemory(String(v)) ?? 0)} per node`,
  mode: (v) => `mode ${v}`,
  profile: (v) => `job profile ${v}`,
};

export function requestWords(request: Record<string, number | string>): string {
  const parts = Object.entries(request).map(([k, v]) => REQUEST_WORDS[k]?.(v) ?? `${k} ${v}`);
  return parts.length ? parts.join(', ') : 'the defaults';
}

const asSet = (request: Request) =>
  Object.fromEntries(Object.entries(cleanRequest(request)).map(([k, v]) => [k.replaceAll('_', '-'), v as number | string]));

export function JobSheet({ job, m }: { job: Job; m: Model }) {
  const select = useCompute((s) => s.select);
  const now = useNow(5_000);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const unit = m.units[job.unit];
  const state = jobState(job, now);
  const colour = job.kind === 'shared' ? unitColour(m.colours[job.unit]) : taskColour(job.task);
  async function cancel() {
    const ok = await confirmAction({
      title: job.kind === 'shared' ? `Cancel the shared job of ${unit?.name ?? job.unit}?` : `Cancel this job of ${who(job)}?`,
      body:
        job.kind === 'shared'
          ? 'Slurm ends the job (scancel) and every command running in it stops, for all tasks. Its files stay; the next start makes a new job.'
          : 'Slurm ends the job (scancel) and what runs in it stops. Its files stay, and the task may submit another one.',
      confirmLabel: 'Cancel job',
      danger: true,
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      await cancelJob(job.id);
    } catch (e) {
      setError(refusal(e).message);
    } finally {
      setBusy(false);
    }
  }
  const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString() : '—');
  return (
    <>
      <div className="cx-sheet__head" style={{ ['--cx-unit' as string]: colour }}>
        <span className="cx-sheet__icon cx-sheet__icon--unit">{job.kind === 'shared' ? <Boxes size={16} /> : <Bot size={16} />}</span>
        <div className="cx-sheet__titles">
          <div className="cx-sheet__title">{job.kind === 'shared' ? 'Shared job' : 'Private job'}</div>
          <div className="cx-sheet__sub">
            {job.kind === 'shared' ? 'for every task, on ' : 'of '}
            {job.kind === 'private' &&
              (job.task ? (
                <button type="button" className="cx-link" onClick={() => select({ kind: 'task', id: job.task })}>
                  {job.task_name || job.task}
                </button>
              ) : (
                'a client the dashboard does not know'
              ))}
            {job.kind === 'private' && ' on '}
            <button type="button" className="cx-link" onClick={() => select({ kind: 'unit', id: job.unit })}>
              {unit?.name ?? job.unit}
            </button>
          </div>
        </div>
      </div>
      <div className="cx-job-sheet">
        <div className={`cx-job-state cx-job-state--${state.tone}`} style={{ ['--cx-job' as string]: colour }}>
          <span className="cx-job-state__dot" /> {state.text}
        </div>
        {job.state === 'submission_unknown' && <div className="cx-sheet__note cx-sheet__note--warn">{UNKNOWN_TEXT}</div>}
        {job.state === 'pending' && (
          <div className="cx-sheet__note">
            Slurm starts it when it finds room{job.scheduler_state && job.scheduler_state !== 'PENDING' ? ` (${job.scheduler_state})` : ''}.
          </div>
        )}
        <dl className="cx-facts">
          <dt>Slurm job</dt>
          <dd>{job.slurm_id ? <code>{job.slurm_id}</code> : '—'}</dd>
          <dt>Asked for</dt>
          <dd>{requestWords(job.request)}</dd>
          {job.profile && (
            <>
              <dt>Job profile</dt>
              <dd>
                <code>{job.profile}</code>
                {unit?.job_profiles.find((p) => p.name === job.profile) &&
                  ` · ${optionsText(unit.job_profiles.find((p) => p.name === job.profile)?.options ?? [])}`}
              </dd>
            </>
          )}
          <dt>Node</dt>
          <dd>{job.node || 'not placed yet'}</dd>
          <dt>Submitted</dt>
          <dd>{when(job.created)}</dd>
          {job.ready && (
            <>
              <dt>Running since</dt>
              <dd>{when(job.ready)}</dd>
            </>
          )}
          {job.ended && (
            <>
              <dt>Ended</dt>
              <dd>
                {when(job.ended)} {job.reason && `(${job.reason})`}
              </dd>
            </>
          )}
        </dl>
        {active(job) && (
          <>
            <div className="cx-sheet__row">
              <Button
                size="sm"
                variant="danger"
                disabled={busy || ['submitting', 'submission_unknown', 'stopping'].includes(job.state)}
                onClick={() => void cancel()}
              >
                <X size={13} /> Cancel job
              </Button>
              {busy && <Spinner />}
            </div>
            <div className="cx-sheet__note">
              The job goes on when the login drops or the dashboard stops. Cancel and the time limit end it
              {job.kind === 'shared' ? '.' : ', and so does closing the bridge for its task.'}
            </div>
          </>
        )}
        <ErrorText error={error} />
      </div>
    </>
  );
}

/** The jobs of a unit in its sheet: what runs, logging in, and starting the shared job. */
export function UnitJobs({ unit, m, needsFactor }: { unit: Unit; m: Model; needsFactor: boolean }) {
  const select = useCompute((s) => s.select);
  const setWhatIf = useCompute((s) => s.setWhatIf);
  const request = useCompute((s) => s.whatIf[unit.id]) ?? {};
  const now = useNow(5_000);
  const [factor, setFactor] = useState('');
  const [busy, setBusy] = useState<'login' | 'start' | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState('');
  const [open, setOpen] = useState(false);
  const [config, setConfig] = useState<SlurmConfig | null>(null);
  const machine = unit.parent ?? unit.id;
  const jobs = jobsOf(m.topology.jobs, unit.id);
  const shared = jobs.find((j) => j.kind === 'shared' && active(j));
  const connected = unit.route === 'connected';
  useEffect(() => {
    let current = true;
    loadSlurm(machine).then(
      (next) => current && setConfig(next),
      () => undefined,
    );
    return () => {
      current = false;
    };
  }, [machine]);

  async function go(what: 'login' | 'start') {
    setBusy(what);
    setError(null);
    setNote('');
    try {
      if (what === 'login') await openLogin(unit.id, factor || undefined);
      else {
        const result = await startSharedJob(unit.id, cleanRequest(request), factor || undefined);
        setNote(result.note);
        if (result.job && !result.note) select({ kind: 'job', id: result.job.id });
      }
    } catch (e) {
      setError(refusal(e).message);
    } finally {
      setFactor('');
      setBusy(null);
    }
  }
  const wait = needsFactor && !factor;
  const several = (request.nodes ?? 1) > 1;

  return (
    <section className="cx-sheet__section">
      <h3 className="cx-sheet__h">Slurm jobs</h3>
      {jobs.length > 0 && (
        <div className="cx-sheet__list">
          {jobs.map((job) => {
            const state = jobState(job, now);
            return (
              <button
                key={job.id}
                type="button"
                className="cx-sheet__unit"
                style={{ ['--cx-unit' as string]: colourOfIn(job, m) }}
                onClick={() => select({ kind: 'job', id: job.id })}
              >
                <span className="cx-sheet__swatch" />
                {job.kind === 'shared' ? 'Shared job' : who(job)}
                <span className={`cx-sheet__state cx-job-words--${state.tone}`}>{state.text}</span>
              </button>
            );
          })}
        </div>
      )}
      {!jobs.length && (
        <div className="cx-sheet__note">No jobs. The shared job serves every task; each task can submit private ones itself.</div>
      )}
      {needsFactor && (
        <TextInput
          type="password"
          autoComplete="one-time-code"
          aria-label={`Second factor for ${unit.name}`}
          placeholder="one-time code for the login"
          value={factor}
          disabled={busy !== null}
          onChange={(e) => setFactor(e.target.value)}
        />
      )}
      {!shared && unit.job_profiles.length > 0 && (
        <Field label="Job profile" hint="Further sbatch options for this job; see Job profiles below.">
          {(id) => (
            <Select
              id={id}
              value={request.profile ?? ''}
              disabled={busy !== null}
              onChange={(e) => setWhatIf(unit.id, { ...request, profile: e.target.value || null })}
              options={[
                { value: '', label: "none: the machine's settings only" },
                ...unit.job_profiles.map((p) => ({ value: p.name, label: `${p.name} · ${optionsText(p.options)}` })),
              ]}
            />
          )}
        </Field>
      )}
      <div className="cx-sheet__row">
        <Button
          size="sm"
          variant="primary"
          disabled={busy !== null || wait || !!shared || several}
          title={
            shared
              ? 'It runs already; cancel it to start one with another request.'
              : several
                ? MULTI_NODE
                : `Submit it with ${requestWords(asSet(request))}`
          }
          onClick={() => void go('start')}
        >
          <Play size={13} /> {shared ? 'Shared job exists' : 'Start shared job'}
        </Button>
        <Button
          size="sm"
          disabled={busy !== null || connected || wait}
          title={connected ? 'The login is open' : 'Log in without starting a job; jobs that still run are found again'}
          onClick={() => void go('login')}
        >
          <LogIn size={13} /> {connected ? 'Logged in' : 'Open login only'}
        </Button>
        {busy && <Spinner />}
      </div>
      {busy === 'start' && <div className="cx-sheet__note">Logging in and submitting; this can take a minute.</div>}
      {note && <div className="cx-sheet__note cx-sheet__note--warn">{note}</div>}
      <ErrorText error={error} />
      {!shared && (
        <button type="button" className="cx-link" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Hide the request' : `Asks for ${requestWords(asSet(request))}. Change it…`}
        </button>
      )}
      {open && !shared && (config ? <WhatIf unit={unit.id} settings={config.settings} version={config} compact /> : <Spinner />)}
    </section>
  );
}

const colourOfIn = (job: Job, m: Model) => (job.kind === 'shared' ? unitColour(m.colours[job.unit]) : taskColour(job.task));
