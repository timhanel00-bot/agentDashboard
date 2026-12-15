/**
 * The Tasks view (PLAN.md 11.17), the automatic mode: to-dos on the left, one lane per project
 * with its task cards, and a sheet for the item that is open. Everything here also exists on the
 * canvas (a task is a group there), which stays the place for manual steering.
 */
import { ArrowUpRight, BookOpen, FolderInput, LayoutGrid } from 'lucide-react';
import { AnimatePresence, LayoutGroup, MotionConfig } from 'motion/react';
import { useEffect, useState, type DragEvent } from 'react';
import type { ViewParams } from '../../app/store';
import { onEvent, useDashboard } from '../../app/store';
import { EmptyState, ErrorText, Spinner } from '../../ui';
import { usePresets, type Preset } from '../palette/presets';
import { TaskCard } from './Card';
import { LogBook } from './LogBook';
import { TaskSheet } from './Sheet';
import { assignTask, isOpen, TASK_MIME, useBoard, type BoardProject, type TaskView } from './store';
import { AgentsColumn, TodoColumn } from './Todo';
import { showOnCanvas, STATE_LABEL } from './words';
import './board.css';

const byOrder = (a: TaskView, b: TaskView) => a.order - b.order || a.created_at.localeCompare(b.created_at);

function dropHandlers(onDrop: (id: string) => void, setOver: (over: boolean) => void) {
  const isTask = (e: DragEvent) => e.dataTransfer.types.includes(TASK_MIME);
  return {
    onDragOver: (e: DragEvent) => {
      if (!isTask(e)) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = 'move';
      setOver(true);
    },
    onDragLeave: () => setOver(false),
    onDrop: (e: DragEvent) => {
      setOver(false);
      if (!isTask(e)) return;
      e.preventDefault();
      e.stopPropagation();
      useBoard.getState().setDragging(null);
      onDrop(e.dataTransfer.getData(TASK_MIME));
    },
  };
}

function GroupChip({ project, group }: { project: BoardProject; group: BoardProject['groups'][number] }) {
  const [over, setOver] = useState(false);
  const dragging = useBoard((s) => s.dragging);
  const adopt = (id: string) => void assignTask(id, { group: group.id }).catch((error: unknown) => useBoard.setState({ error }));
  return (
    <button
      type="button"
      className="tb-chip"
      data-over={over || undefined}
      title={`Hand the to-do to the group ${group.name} in ${project.name}`}
      onClick={() => dragging && adopt(dragging)}
      {...dropHandlers(adopt, setOver)}
    >
      <FolderInput size={13} aria-hidden /> {group.name}
      <span className="tb-muted">{group.agents}</span>
    </button>
  );
}

function Lane({ project, tasks, presets }: { project: BoardProject; tasks: TaskView[]; presets: Preset[] }) {
  const [over, setOver] = useState(false);
  const dragging = useBoard((s) => s.dragging);
  const open = tasks.filter((t) => isOpen(t) && t.state !== 'todo').sort(byOrder);
  const done = tasks.filter((t) => t.state === 'done').sort(byOrder);
  const counts = (['running', 'review', 'staffing'] as const)
    .map((s) => [s, open.filter((t) => t.state === s).length] as const)
    .filter(([, n]) => n > 0);
  const assign = (id: string) =>
    void assignTask(id, { project: project.id }).catch((error: unknown) => useBoard.setState({ error }));
  return (
    <section className="tb-lane" aria-label={`Project ${project.name}`} data-over={over || undefined} {...dropHandlers(assign, setOver)}>
      <header className="tb-lane__head">
        <h3 className="tb-lane__name">{project.name}</h3>
        <span className="tb-muted tb-lane__counts">
          {counts.length ? counts.map(([s, n]) => `${n} ${STATE_LABEL[s].toLowerCase()}`).join(' · ') : 'no open tasks'}
        </span>
        <span className="ad-spacer" />
        <button type="button" className="tb-link" onClick={() => void showOnCanvas(project.id)}>
          Canvas <ArrowUpRight size={13} aria-hidden />
        </button>
      </header>
      {dragging && (
        <div className="tb-lane__drop">
          <span>Drop to start it here in a new group</span>
          {project.groups.length > 0 && <span className="tb-muted">or hand it to a group:</span>}
          {project.groups.map((g) => (
            <GroupChip key={g.id} project={project} group={g} />
          ))}
        </div>
      )}
      {open.length > 0 ? (
        <div className="tb-grid">
          {open.map((t) => (
            <TaskCard key={t.id} task={t} presets={presets} ordered={open} />
          ))}
        </div>
      ) : (
        !dragging && <div className="tb-lane__empty tb-muted">Drag a to-do here to start it in {project.name}.</div>
      )}
      {done.length > 0 && (
        <details className="tb-done">
          <summary>Done ({done.length}) · all finished tasks stay in the log book</summary>
          <ul>
            {done.map((t) => (
              <li key={t.id}>
                <button type="button" className="tb-done__item" onClick={() => useBoard.getState().select(t.id)}>
                  {t.title}
                </button>
                <span className="tb-muted">{t.milestones.at(-1)?.text ?? ''}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

export function BoardView({ params }: { params: ViewParams; close: () => void }) {
  const tasks = useBoard((s) => s.tasks);
  const projects = useBoard((s) => s.projects);
  const loaded = useBoard((s) => s.loaded);
  const error = useBoard((s) => s.error);
  const selected = useBoard((s) => (s.selected ? s.tasks[s.selected] : undefined));
  const tabs = useDashboard((s) => s.projects);
  const { presets, loaded: presetsLoaded, load: loadPresets } = usePresets();
  const [page, setPage] = useState<'board' | 'log'>('board');

  useEffect(() => {
    void useBoard.getState().load();
    if (!presetsLoaded) void loadPresets();
  }, [presetsLoaded, loadPresets]);
  useEffect(() => {
    if (params.task) useBoard.getState().select(params.task);
  }, [params.task]);
  useEffect(() => {
    // Groups come and go on the canvas: the lanes' free groups follow, one reload per burst.
    let timer: ReturnType<typeof setTimeout> | null = null;
    const reload = (e: { type: string }) => {
      if (e.type !== 'node.created' && e.type !== 'node.deleted' && !e.type.startsWith('project')) return;
      if (timer) return;
      timer = setTimeout(() => {
        timer = null;
        void useBoard.getState().load();
      }, 300);
    };
    const offs = [onEvent('node', reload), onEvent('project', reload)];
    return () => {
      offs.forEach((off) => off());
      if (timer) clearTimeout(timer);
    };
  }, []);
  useEffect(() => () => useBoard.setState({ selected: null, dragging: null, error: null }), []);

  const all = Object.values(tasks);
  // Lanes in tab order; the board's list is the fallback before the tabs are loaded.
  const order = new Map(tabs.map((p, i) => [p.id, i]));
  const lanes = [...projects].sort((a, b) => (order.get(a.id) ?? 1e9) - (order.get(b.id) ?? 1e9));

  return (
    <MotionConfig reducedMotion="user">
      <div className="tb-view" data-sheet={selected ? '' : undefined}>
        <aside className="tb-side">
          <TodoColumn tasks={all.sort(byOrder)} projects={lanes} />
          <AgentsColumn presets={presets} />
        </aside>
        <main className="tb-lanes">
          <div className="tb-pages" role="tablist" aria-label="Tasks view">
            <button type="button" role="tab" aria-selected={page === 'board'} className="tb-page" onClick={() => setPage('board')}>
              <LayoutGrid size={14} aria-hidden /> Board
            </button>
            <button type="button" role="tab" aria-selected={page === 'log'} className="tb-page" onClick={() => setPage('log')}>
              <BookOpen size={14} aria-hidden /> Log book
            </button>
          </div>
          <ErrorText error={error} />
          {page === 'log' ? (
            <LogBook projects={lanes} />
          ) : !loaded ? (
            <div className="tb-loading">
              <Spinner />
            </div>
          ) : lanes.length === 0 ? (
            <EmptyState>No projects yet.</EmptyState>
          ) : (
            <LayoutGroup>
              {lanes.map((p) => (
                <Lane key={p.id} project={p} tasks={all.filter((t) => t.project === p.id)} presets={presets} />
              ))}
            </LayoutGroup>
          )}
        </main>
        <AnimatePresence>{selected && <TaskSheet key="sheet" task={selected} />}</AnimatePresence>
      </div>
    </MotionConfig>
  );
}
