/**
 * Slurm jobs: the lane of tiles in a unit's module (the shared job in the unit's colour, a
 * private one in its task's), the sheet of one job, and starting and steering them from the unit.
 */
import { Bot, Boxes, LogIn, Play, Plus, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { Schemas } from '../../api/types';
import { Button, ErrorText, Spinner, TextInput, confirmAction } from '../../ui';
import { unitColour } from '../bridge/units';
import type { Model, Unit } from './derive';
import { KindChip } from './KindChip';
import { kindsOf, placedOn, sharedUnit, sizeWords, timeRange, type JobKind } from './kinds';
import { jobState, memoryWords, parseMemory, refusal, taskColour, UNKNOWN_TEXT, type Job } from './slurm';
import { cancelJob, loadJobWhy, openLogin, startSharedJob, useCompute, useNow } from './store';

export const active = (job: Job) => job.state !== 'terminal';

/** The unit's jobs: the shared one first, then the private ones, newest last. */
export function jobsOf(jobs: Job[], unit: string): Job[] {
  return jobs
    .filter((j) => j.unit === unit)
    .sort((a, b) => Number(b.kind === 'shared') - Number(a.kind === 'shared') || (a.created ?? '').localeCompare(b.created ?? ''));
}

export const who = (job: Job) => (job.kind === 'shared' ? 'shared' : job.task_name || 'a client');
export const colourOf = (job: Job) => (job.kind === 'shared' ? 'var(--cx-unit)' : taskColour(job.task));

/** "12 min" for a running tile, "queued", "?" … */
export function shortState(job: Job, text: string): string {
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
};

export function requestWords(request: Record<string, number | string>): string {
  const parts = Object.entries(request).map(([k, v]) => REQUEST_WORDS[k]?.(v) ?? `${k} ${v}`);
  return parts.length ? parts.join(', ') : 'the defaults';
}

/** Why the job waits or never started, asked again every minute while it waits. */
function Why({ job }: { job: Job }) {
  const [why, setWhy] = useState<Schemas['JobWhy'] | null>(null);
  const asks = job.state === 'pending' || (job.state === 'terminal' && job.reason.endsWith('prepare_failed'));
  useEffect(() => {
    setWhy(null);
    if (!asks) return;
    let gone = false;
    const load = () => void loadJobWhy(job.id).then((w) => !gone && setWhy(w), () => undefined);
    load();
    const timer = job.state === 'pending' ? setInterval(load, 60_000) : undefined;
    return () => {
      gone = true;
      clearInterval(timer);
    };
  }, [job.id, job.state, asks]);
  if (!asks) return null;
  if (!why?.text) return <div className="cx-sheet__note">{job.state === 'pending' ? 'Waiting in the queue of Slurm.' : 'Looking for the cause…'}</div>;
  return (
    <div className={`cx-sheet__note${why.fix ? ' cx-sheet__note--warn' : ''}`} role="status">
      {why.text}
      {why.fix && ` ${why.fix}`}
      {why.estimated_start && ` Slurm expects to start it at ${new Date(why.estimated_start).toLocaleString()} or earlier.`}
    </div>
  );
}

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
        <Why job={job} />
        <dl className="cx-facts">
          <dt>Slurm job</dt>
          <dd>{job.slurm_id ? <code>{job.slurm_id}</code> : '—'}</dd>
          {job.job_kind && (
            <>
              <dt>Job kind</dt>
              <dd>
                <button
                  type="button"
                  className="cx-link"
                  onClick={() => {
                    const machine = unit?.parent ?? job.unit;
                    select({ kind: 'job-kind', id: `${machine}/${job.job_kind}`, machine, name: job.job_kind });
                  }}
                >
                  {job.job_kind}
                </button>
              </dd>
            </>
          )}
          <dt>Asked for</dt>
          <dd>{Object.keys(job.request).length || !job.job_kind ? requestWords(job.request) : 'what its kind gives'}</dd>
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
  const now = useNow(5_000);
  const [factor, setFactor] = useState('');
  const [busy, setBusy] = useState<'login' | 'start' | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState('');
  const machine = unit.parent ?? unit.id;
  const kinds = kindsOf(m.topology.job_kinds, unit);
  const here = placedOn(kinds, unit.id);
  /** The shared job has one kind and runs in one environment. */
  const sharedAt = sharedUnit(kinds);
  const sharedKind = sharedAt === unit.id ? (here.find((k) => k.name === kinds?.shared) ?? null) : null;
  const jobs = jobsOf(m.topology.jobs, unit.id);
  const shared = jobs.find((j) => j.kind === 'shared' && active(j));
  const connected = unit.route === 'connected';
  async function go(what: 'login' | 'start') {
    setBusy(what);
    setError(null);
    setNote('');
    try {
      if (what === 'login') await openLogin(unit.id, factor || undefined);
      else {
        const result = await startSharedJob(unit.id, factor || undefined);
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
  const pick = (kind: JobKind) => select({ kind: 'job-kind', id: `${machine}/${kind.name}`, machine, name: kind.name });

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
      {kinds && (
        <>
          <div className="cx-kind-list">
            {here.map((kind) => (
              <KindChip key={kind.name} kind={kind} kinds={kinds} onClick={() => pick(kind)} />
            ))}
            <button type="button" className="cx-link" onClick={() => select({ kind: 'new-kind', id: unit.id, preset: 'custom' })}>
              <Plus size={11} /> job kind
            </button>
          </div>
          <div className={`cx-sheet__note${here.length ? '' : ' cx-sheet__note--warn'}`}>
            {!here.length
              ? 'No job kind is placed here, so the gateway refuses every job of this environment.'
              : sharedKind
                ? `The shared job runs as ${sharedKind.name}: ${sizeWords(sharedKind)}, ${timeRange(sharedKind)}.`
                : sharedAt
                  ? `The machine's shared job runs as ${kinds.shared} in ${m.units[sharedAt]?.name ?? sharedAt}: tasks submit their own jobs here.`
                  : 'The machine has no kind for a shared job: tasks submit their own jobs.'}
          </div>
        </>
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
      <div className="cx-sheet__row">
        <Button
          size="sm"
          variant="primary"
          disabled={busy !== null || wait || !!shared || !sharedKind}
          title={
            shared
              ? 'It runs already; cancel it to start another one.'
              : sharedKind
                ? `Submit it as ${sharedKind.name}`
                : 'The shared job of the machine does not run in this environment.'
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
    </section>
  );
}

const colourOfIn = (job: Job, m: Model) => (job.kind === 'shared' ? unitColour(m.colours[job.unit]) : taskColour(job.task));
