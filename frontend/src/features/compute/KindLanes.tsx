/**
 * The lanes of a unit that runs in Slurm jobs: one row per kind placed on the unit, its name
 * first, then its jobs; a unit without a kind says that its jobs are refused.
 */
import { Bot, Boxes, CircleHelp, Plus } from 'lucide-react';
import { useMemo } from 'react';
import type { Unit } from './derive';
import { active, colourOf, jobsOf, shortState, who } from './Jobs';
import { KindChip } from './KindChip';
import { kindColour, kindsOf, placedOn, sharedUnit, type JobKinds } from './kinds';
import { jobState, type Job } from './slurm';
import { useCompute, useNow } from './store';

function JobTile({ job, now }: { job: Job; now: number }) {
  const select = useCompute((s) => s.select);
  const selected = useCompute((s) => s.selection?.kind === 'job' && s.selection.id === job.id);
  const state = jobState(job, now);
  return (
    <button
      type="button"
      className={`cx-job cx-job--${state.tone}${selected ? ' cx-job--selected' : ''}`}
      style={{ ['--cx-job' as string]: colourOf(job) }}
      title={`${job.kind === 'shared' ? 'Shared job' : `Private job of ${who(job)}`}: ${state.text}${job.slurm_id ? ` (Slurm ${job.slurm_id})` : ''}`}
      onClick={() => select({ kind: 'job', id: job.id })}
    >
      {state.tone === 'warn' ? <CircleHelp size={11} /> : job.kind === 'shared' ? <Boxes size={11} /> : <Bot size={11} />}
      <span className="cx-job__name">{who(job)}</span>
      <span className="cx-job__state">{shortState(job, state.text)}</span>
    </button>
  );
}

/** One row per kind, its name first, then its jobs. */
function KindLanes({ unit, kinds, jobs, now }: { unit: Unit; kinds: JobKinds; jobs: Job[]; now: number }) {
  const select = useCompute((s) => s.select);
  const selection = useCompute((s) => s.selection);
  const over = useCompute((s) => s.kindOver === unit.id);
  const here = placedOn(kinds, unit.id);
  const machine = kinds.machine;
  if (!here.length)
    return (
      <div className={`cx-lane cx-lane--kinds cx-lane--none${over ? ' cx-lane--over' : ''}`} aria-label={`Job kinds of ${unit.name}`}>
        {jobs.slice(0, 1).map((job) => (
          <JobTile key={job.id} job={job} now={now} />
        ))}
        <button
          type="button"
          className="cx-lane__none"
          title="No job kind is placed here: jobs of this environment are refused. Drag one from the shelf, or click to pick."
          onClick={() => select({ kind: 'new-kind', id: unit.id, preset: 'custom' })}
        >
          <Plus size={12} /> no job kind yet: jobs are refused
        </button>
      </div>
    );
  const names = here.map((k) => k.name);
  return (
    <div className={`cx-lane cx-lane--kinds${over ? ' cx-lane--over' : ''}`} aria-label={`Job kinds of ${unit.name}`}>
      {here.map((kind, row) => {
        // A job of a kind that is not placed here any more shows in the first row.
        const own = jobs.filter((j) => j.job_kind === kind.name || (row === 0 && !names.includes(j.job_kind)));
        const shared = kinds.shared === kind.name && sharedUnit(kinds) === unit.id;
        const runs = own.some((j) => j.kind === 'shared' && active(j));
        const room = shared && !runs ? 1 : 2;
        const shown = own.slice(0, own.length > room ? room - 1 : room);
        const rest = own.length - shown.length;
        const picked = selection?.kind === 'job-kind' && selection.machine === machine && selection.name === kind.name;
        return (
          <div key={kind.name} className="cx-kind-row" style={{ ['--cx-kind' as string]: kindColour(kind.name) }}>
            <KindChip
              kind={kind}
              kinds={kinds}
              selected={picked}
              onClick={() =>
                select({
                  kind: 'job-kind',
                  id: `${machine}/${kind.name}`,
                  machine,
                  name: kind.name,
                })
              }
            />
            {shown.map((job) => (
              <JobTile key={job.id} job={job} now={now} />
            ))}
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
            {shared && !runs && (
              <button
                type="button"
                className="cx-lane__add"
                aria-label={`Start the shared job of ${unit.name}`}
                title="No shared job runs. Start it in the panel."
                onClick={() => select({ kind: 'unit', id: unit.id })}
              >
                <Plus size={12} /> shared job
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** The lanes of `unit`. */
export function KindLane({ unit }: { unit: Unit }) {
  const all = useCompute((s) => s.topology?.jobs);
  const kinds = useCompute((s) => kindsOf(s.topology?.job_kinds, unit));
  const now = useNow();
  const jobs = useMemo(() => jobsOf(all ?? [], unit.id), [all, unit.id]);
  return kinds ? <KindLanes unit={unit} kinds={kinds} jobs={jobs} now={now} /> : null;
}
