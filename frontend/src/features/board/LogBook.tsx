/**
 * The log book (PLAN.md 11.17): every task by its state. Open ones (to do, not yet started,
 * running, in review) come from the board as they are now; completed ones are kept as they were
 * when they were closed, newest completion first, after the item, its team or its project are
 * gone. A chip per state filters; the search is a regular expression (case ignored) over title,
 * goal, milestones, team and group.
 */
import { ChevronDown, ChevronRight, Flag, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { onEvent } from '../../app/store';
import { Button, confirmAction, EmptyState, ErrorText, Select, Spinner, TextInput } from '../../ui';
import { compact } from './size';
import { fetchLog, forgetLogEntry, useBoard, type BoardProject, type LogEntry, type TaskState, type TaskView } from './store';
import { DIFFICULTY_TITLE, PRIORITY_TITLE, STATE_TONE } from './words';

const PAGE = 100;

/** The states in the order the log book lists them, with the log book's names for them. */
export const LOG_STATES: [TaskState, string][] = [
  ['todo', 'To do'],
  ['staffing', 'Not yet started'],
  ['running', 'Running'],
  ['review', 'In review'],
  ['done', 'Completed'],
];
const LOG_LABEL = Object.fromEntries(LOG_STATES) as Record<TaskState, string>;

/** Whether an open task matches the search (the same fields as the server searches). */
function matches(task: TaskView, pattern: RegExp | null): boolean {
  if (!pattern) return true;
  const text = [
    task.title,
    task.description ?? '',
    task.group_name ?? '',
    ...task.milestones.map((m) => m.text),
    ...task.members.map((m) => m.name),
  ].join('\n');
  return pattern.test(text);
}

function OpenEntry({ task }: { task: TaskView }) {
  const [open, setOpen] = useState(false);
  const lead = task.members.find((m) => m.lead);
  return (
    <li className="tb-log__entry" data-open={open || undefined}>
      <button type="button" className="tb-log__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
        <span className="tb-log__state" data-tone={STATE_TONE[task.state]}>
          {LOG_LABEL[task.state]}
        </span>
        <span className="tb-log__title">{task.title}</span>
        {task.priority !== null && (
          <span className="tb-rating" data-kind="priority" data-level={task.priority} title={`Priority ${task.priority}`}>
            <Flag size={11} aria-hidden />
            {PRIORITY_TITLE[task.priority]}
          </span>
        )}
      </button>
      <div className="tb-log__line tb-muted">
        {task.members.length ? task.members.map((m) => m.name).join(', ') : 'no team'}
        {lead && ` · led by ${lead.name}`}
        {task.started_at && ` · started ${day(task.started_at)}`}
        {!open && task.milestones.length > 0 && ` · ${task.milestones.at(-1)!.text}`}
      </div>
      {open && (
        <div className="tb-log__body">
          {task.description && <p className="tb-log__goal">{task.description}</p>}
          {task.milestones.length > 0 && (
            <ol className="tb-log__milestones">
              {task.milestones.map((m) => (
                <li key={m.id}>
                  <span className="tb-muted">{day(m.at)} </span>
                  {m.text}
                </li>
              ))}
            </ol>
          )}
          <div className="tb-log__facts tb-muted">
            {task.group_name && <span>Group {task.group_name}</span>}
            <span>created {day(task.created_at)}</span>
          </div>
        </div>
      )}
    </li>
  );
}

const day = (iso: string) =>
  new Date(iso).toLocaleDateString(undefined, { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' });
const time = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });

/** "3 d 4 h" from start (or creation) to completion. */
function took(entry: LogEntry): string {
  const ms = Date.parse(entry.done_at) - Date.parse(entry.started_at ?? entry.created_at);
  if (!(ms > 0)) return '';
  const hours = Math.round(ms / 3_600_000);
  if (hours < 1) return `${Math.max(1, Math.round(ms / 60_000))} min`;
  return hours < 48 ? `${hours} h` : `${Math.floor(hours / 24)} d ${hours % 24} h`;
}

function Entry({ entry, onForget }: { entry: LogEntry; onForget: () => void }) {
  const [open, setOpen] = useState(false);
  const lead = entry.members.find((m) => m.lead);
  const duration = took(entry);
  return (
    <li className="tb-log__entry" data-open={open || undefined}>
      <button type="button" className="tb-log__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
        <span className="tb-log__time">{time(entry.done_at)}</span>
        <span className="tb-log__title">{entry.title}</span>
        {entry.priority !== null && (
          <span className="tb-rating" data-kind="priority" data-level={entry.priority} title={`Priority ${entry.priority}`}>
            <Flag size={11} aria-hidden />
            {PRIORITY_TITLE[entry.priority]}
          </span>
        )}
        {entry.difficulty !== null && (
          <span className="tb-rating" data-kind="difficulty" title={`Difficulty ${entry.difficulty}: ${DIFFICULTY_TITLE[entry.difficulty]}`}>
            <span className="tb-difficulty" aria-hidden>
              {[1, 2, 3, 4, 5].map((n) => (
                <span key={n} className="tb-difficulty__dot" data-on={entry.difficulty! >= n || undefined} />
              ))}
            </span>
          </span>
        )}
        <span className="ad-spacer" />
        {entry.project_name && <span className="tb-log__project">{entry.project_name}</span>}
      </button>
      <div className="tb-log__line tb-muted">
        {entry.members.length ? entry.members.map((m) => m.name).join(', ') : 'no team'}
        {lead && ` · led by ${lead.name}`}
        {duration && ` · took ${duration}`}
        {entry.closed > 1 && ` · closed ${entry.closed} times`}
        {!open && entry.milestones.length > 0 && ` · ${entry.milestones.at(-1)!.text}`}
      </div>
      {open && (
        <div className="tb-log__body">
          {entry.description && <p className="tb-log__goal">{entry.description}</p>}
          {entry.milestones.length > 0 && (
            <ol className="tb-log__milestones">
              {entry.milestones.map((m) => (
                <li key={m.id}>
                  <span className="tb-muted">{day(m.at)} </span>
                  {m.text}
                  {m.percent !== null && m.percent !== undefined && <span className="tb-muted"> ({m.percent} %)</span>}
                </li>
              ))}
            </ol>
          )}
          <div className="tb-log__facts tb-muted">
            {entry.group_name && <span>Group {entry.group_name}</span>}
            {entry.origin === 'observed' && <span>raised by {entry.created_by_name ?? 'an agent'}</span>}
            {entry.priority_by && <span>priority by {entry.priority_by}</span>}
            {entry.difficulty_by && <span>difficulty by {entry.difficulty_by}</span>}
            {entry.metrics && (
              <span>
                {entry.metrics.messages} messages · ~{compact(entry.metrics.tokens)} tokens read
              </span>
            )}
            <span>created {day(entry.created_at)}</span>
          </div>
          <Button size="sm" variant="danger" onClick={onForget}>
            <Trash2 size={13} aria-hidden /> Remove from log book
          </Button>
        </div>
      )}
    </li>
  );
}

export function LogBook({ projects }: { projects: BoardProject[] }) {
  const [query, setQuery] = useState('');
  const [debounced, setDebounced] = useState('');
  const [project, setProject] = useState('');
  const [entries, setEntries] = useState<LogEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [shown, setShown] = useState<Set<TaskState>>(() => new Set(LOG_STATES.map(([s]) => s)));
  const tasks = useBoard((s) => s.tasks);
  const showDone = shown.has('done');

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);

  const load = useCallback(
    async (more = false) => {
      if (!showDone) {
        setEntries([]);
        setTotal(0);
        setLoading(false);
        return;
      }
      setLoading(true);
      try {
        const page = await fetchLog({
          q: debounced || undefined,
          project: project || undefined,
          limit: PAGE,
          offset: more ? entries.length : 0,
        });
        setEntries((prev) => (more ? [...prev, ...page.entries] : page.entries));
        setTotal(page.total);
        setError(null);
      } catch (err) {
        setError(err);
      } finally {
        setLoading(false);
      }
    },
    // entries.length only matters for "more", which the button passes explicitly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [debounced, project, showDone],
  );

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(
    () =>
      onEvent('board', (e) => {
        if (e.type === 'board.logged' || e.type === 'board.unlogged') void load();
      }),
    [load],
  );

  const forget = async (entry: LogEntry) => {
    const ok = await confirmAction({
      title: 'Remove from the log book?',
      body: `"${entry.title}" leaves the log book for good. The task itself is not touched.`,
      confirmLabel: 'Remove',
      danger: true,
    });
    if (!ok) return;
    try {
      await forgetLogEntry(entry.id);
      setEntries((prev) => prev.filter((e) => e.id !== entry.id));
      setTotal((t) => t - 1);
    } catch (err) {
      setError(err);
    }
  };

  let pattern: RegExp | null = null;
  try {
    pattern = debounced ? new RegExp(debounced, 'i') : null;
  } catch {
    pattern = /(?!)/; // an invalid expression matches nothing; the server names the error
  }
  const openTasks = Object.values(tasks).filter(
    (t) => t.state !== 'done' && shown.has(t.state) && (!project || t.project === project) && matches(t, pattern),
  );
  const openByState = LOG_STATES.filter(([s]) => s !== 'done')
    .map(([s, label]) => [label, openTasks.filter((t) => t.state === s)] as const)
    .filter(([, list]) => list.length > 0);
  const toggle = (state: TaskState) =>
    setShown((prev) => {
      const next = new Set(prev);
      if (next.has(state)) next.delete(state);
      else next.add(state);
      return next;
    });

  const days: [string, LogEntry[]][] = [];
  for (const entry of entries) {
    const key = day(entry.done_at);
    const last = days.at(-1);
    if (last && last[0] === key) last[1].push(entry);
    else days.push([key, [entry]]);
  }

  return (
    <section className="tb-log" aria-label="Log book">
      <div className="tb-log__bar">
        <TextInput
          aria-label="Search the log book (regular expression)"
          placeholder="Search: regular expression, e.g. grid|mesh"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          spellCheck={false}
        />
        <Select
          aria-label="Project"
          value={project}
          onChange={(e) => setProject(e.target.value)}
          options={[{ value: '', label: 'All projects' }, ...projects.map((p) => ({ value: p.id, label: p.name }))]}
        />
        <span className="tb-muted tb-log__count">
          {openTasks.length} open · {total} completed, newest first
        </span>
      </div>
      <div className="tb-log__states" role="group" aria-label="Show tasks that are">
        {LOG_STATES.map(([state, label]) => (
          <button
            key={state}
            type="button"
            className="tb-log__chip"
            aria-pressed={shown.has(state)}
            data-tone={STATE_TONE[state]}
            onClick={() => toggle(state)}
          >
            {label}
          </button>
        ))}
      </div>
      <ErrorText error={error} />
      {openByState.map(([label, list]) => (
        <div key={label} className="tb-log__day">
          <h4 className="tb-log__date">
            {label} ({list.length})
          </h4>
          <ul className="tb-log__list">
            {list.map((t) => (
              <OpenEntry key={t.id} task={t} />
            ))}
          </ul>
        </div>
      ))}
      {loading && !entries.length && showDone ? (
        <div className="tb-loading">
          <Spinner />
        </div>
      ) : !entries.length ? (
        !openTasks.length && (
          <EmptyState>
            {!shown.size ? 'Choose a state above.' : debounced || project ? 'Nothing matches.' : 'No tasks yet.'}
          </EmptyState>
        )
      ) : (
        <>
          {openByState.length > 0 && <h3 className="tb-log__section">Completed</h3>}
          {days.map(([label, list]) => (
            <div key={label} className="tb-log__day">
              <h4 className="tb-log__date">{label}</h4>
              <ul className="tb-log__list">
                {list.map((e) => (
                  <Entry key={e.id} entry={e} onForget={() => void forget(e)} />
                ))}
              </ul>
            </div>
          ))}
          {entries.length < total && (
            <Button size="sm" disabled={loading} onClick={() => void load(true)}>
              Show more ({total - entries.length})
            </Button>
          )}
        </>
      )}
    </section>
  );
}
