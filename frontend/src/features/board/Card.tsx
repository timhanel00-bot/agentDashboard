/**
 * A task card on a project's lane. Its size says how big the work is (size.ts); bigger cards
 * show more. Dropping a preset on it opens the create dialog for a new member.
 */
import { Bell, Bot, Eye, GripVertical, MessageSquare, Users } from 'lucide-react';
import { motion } from 'motion/react';
import { useState, type DragEvent } from 'react';
import { Badge, Button } from '../../ui';
import { PresetIcon } from '../canvas/icons';
import { BLANK_MIME, PRESET_MIME, type Preset } from '../palette/presets';
import { Menu, type MenuEntry } from './Menu';
import { cardSize, compact, type CardSize } from './size';
import { Ratings } from './Ratings';
import { closeTask, continueTask, moveTask, startTask, useBoard, type TaskView } from './store';
import { openAddAgent, showOnCanvas, STATE_LABEL, STATE_TONE, tokensText, WARNING_TEXT } from './words';

const DROPS = [PRESET_MIME, BLANK_MIME];
/** A card dragged by its grip to another place in its lane. */
export const CARD_MIME = 'application/x-agent-dashboard-card';
let moving: { id: string; project: string | null } | null = null;
const LIVE = new Set(['starting', 'idle', 'working', 'waiting', 'blocked']);
const isAgentDrag = (e: DragEvent) => DROPS.some((m) => e.dataTransfer.types.includes(m));

export function sizeOf(task: TaskView): CardSize {
  return cardSize({ difficulty: task.difficulty, ...task.metrics });
}

/** One dot per member in its state colour. */
export function MemberDots({ task }: { task: TaskView }) {
  if (!task.members.length) return <span className="tb-muted">no agents</span>;
  return (
    <span className="tb-dots" aria-label={`${task.members.length} agents`}>
      {task.members.map((m) => (
        <span
          key={m.id}
          className="tb-dot"
          data-lead={m.lead || undefined}
          title={`${m.name}: ${m.state}${m.lead ? ' (lead)' : ''}`}
          style={{ background: `var(--state-${m.state}, var(--color-text-faint))` }}
        />
      ))}
    </span>
  );
}

export function Progress({ task }: { task: TaskView }) {
  const last = task.milestones.at(-1);
  return (
    <div className="tb-progress-row">
      <div
        className="tb-progress"
        role="progressbar"
        aria-label="progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={task.progress ?? undefined}
      >
        <div className="tb-progress__bar" style={{ width: `${task.progress ?? 0}%` }} />
      </div>
      {last && (
        <div className="tb-milestone" title={last.text}>
          {last.text}
        </div>
      )}
    </div>
  );
}

export function Metrics({ task }: { task: TaskView }) {
  const { agents, messages, tokens } = task.metrics;
  return (
    <span className="tb-metrics">
      <span title={`${agents} agents`}>
        <Users size={12} aria-hidden /> {agents}
      </span>
      <span title={`${messages} messages sent by its agents`}>
        <MessageSquare size={12} aria-hidden /> {compact(messages)}
      </span>
      <span title={tokensText(task.metrics)}>~{compact(tokens)} read</span>
    </span>
  );
}

/** Where a dragged card would land: before or after this one (by the pointer's side). */
type Side = 'before' | 'after';

export function TaskCard({ task, presets, ordered = [] }: { task: TaskView; presets: Preset[]; ordered?: TaskView[] }) {
  const select = useBoard((s) => s.select);
  const selected = useBoard((s) => s.selected === task.id);
  const [over, setOver] = useState(false);
  const [side, setSide] = useState<Side | null>(null);
  const [busy, setBusy] = useState(false);
  const isMove = (e: DragEvent) =>
    e.dataTransfer.types.includes(CARD_MIME) && moving !== null && moving.id !== task.id && moving.project === task.project;
  const size = sizeOf(task);
  const lead = task.members.find((m) => m.lead);
  const leadPreset = presets.find((p) => p.id === lead?.preset);
  const big = size !== 's';
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      useBoard.setState({ error });
    } finally {
      setBusy(false);
    }
  };
  // Continue: reopen if needed and start the members that do not run; each resumes its session.
  const stopped = task.members.filter((m) => !LIVE.has(m.state)).length;
  const reopen = task.state === 'review' || task.state === 'done';
  const resumable = task.members.length > 0 && (reopen || (task.state === 'running' && stopped > 0));
  const agents = `${stopped} stopped agent${stopped === 1 ? '' : 's'}`;
  const entries: MenuEntry[] = [
    ...(resumable
      ? [
          { heading: 'Task' },
          {
            id: 'continue',
            label: `${reopen ? 'Reopen and continue' : 'Continue'}${stopped ? ` (start ${agents})` : ''}`,
            onSelect: () => void run(() => continueTask(task.id)),
          },
        ]
      : []),
    { heading: 'Add agent' },
    ...presets.map((p) => ({ id: `add-${p.id}`, label: `Add ${p.name}`, onSelect: () => void openAddAgent(task, p) })),
    { id: 'add-blank', label: 'Add blank agent…', onSelect: () => void openAddAgent(task, null) },
    { heading: 'Manual mode' },
    {
      id: 'canvas',
      label: 'Show on canvas',
      onSelect: () => void showOnCanvas(task.project!, task.group ? { id: task.group } : undefined),
    },
  ];
  return (
    <motion.article
      layout
      transition={{ type: 'spring', stiffness: 380, damping: 36 }}
      className="tb-card"
      data-size={size}
      data-state={task.state}
      data-selected={selected || undefined}
      data-over={over || undefined}
      data-drop={side ?? undefined}
      aria-label={`Task ${task.title}`}
      onClick={() => select(task.id)}
      onDragOver={(e) => {
        if (isMove(e)) {
          e.preventDefault();
          e.stopPropagation(); // not a drop on the lane
          e.dataTransfer.dropEffect = 'move';
          const box = e.currentTarget.getBoundingClientRect();
          setSide(e.clientX > box.left + box.width / 2 ? 'after' : 'before');
          return;
        }
        if (!isAgentDrag(e)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
        setOver(true);
      }}
      onDragLeave={() => (setOver(false), setSide(null))}
      onDrop={(e) => {
        setOver(false);
        setSide(null);
        if (isMove(e) && moving) {
          e.preventDefault();
          e.stopPropagation();
          const id = moving.id;
          void moveTask(ordered, id, task.id, side === 'after').catch((error: unknown) => useBoard.setState({ error }));
          return;
        }
        if (!isAgentDrag(e)) return;
        e.preventDefault();
        const id = e.dataTransfer.getData(PRESET_MIME);
        void openAddAgent(task, presets.find((p) => p.id === id) ?? null);
      }}
    >
      <header className="tb-card__head">
        <span
          className="tb-card__grip"
          draggable
          title="Drag to reorder"
          aria-label={`Drag ${task.title} to reorder`}
          onClick={(e) => e.stopPropagation()}
          onDragStart={(e) => {
            e.stopPropagation();
            moving = { id: task.id, project: task.project ?? null };
            e.dataTransfer.setData(CARD_MIME, task.id);
            e.dataTransfer.setData('text/plain', task.title);
            e.dataTransfer.effectAllowed = 'move';
            const card = e.currentTarget.closest('.tb-card');
            if (card) e.dataTransfer.setDragImage(card, 16, 16);
          }}
          onDragEnd={() => {
            moving = null;
          }}
        >
          <GripVertical size={14} aria-hidden />
        </span>
        <button type="button" className="tb-card__title" onClick={(e) => (e.stopPropagation(), select(task.id))}>
          {task.title}
        </button>
        <Badge tone={STATE_TONE[task.state]}>{STATE_LABEL[task.state]}</Badge>
      </header>
      <Ratings task={task} />
      {task.origin === 'observed' && (
        <div className="tb-observed" title="Raised by an observing agent for work in manual mode">
          <Eye size={12} aria-hidden /> observed{task.created_by_name ? ` by ${task.created_by_name}` : ''}
        </div>
      )}
      {big && lead && (
        <div className="tb-lead" title="Leads this item">
          <span className="tb-lead__icon">
            {leadPreset ? <PresetIcon name={leadPreset.icon} preset={leadPreset.id} logo={leadPreset.logo} size={13} /> : <Bot size={13} />}
          </span>
          {lead.name}
        </div>
      )}
      {(size === 'l' || size === 'xl') && task.description && <p className="tb-card__desc">{task.description}</p>}
      <Progress task={task} />
      {size === 'xl' && task.milestones.length > 1 && (
        <ul className="tb-card__milestones">
          {task.milestones
            .slice(-4, -1)
            .reverse()
            .map((m) => (
              <li key={m.id}>{m.text}</li>
            ))}
        </ul>
      )}
      {task.warnings.slice(0, big ? undefined : 1).map((w) => (
        <div key={w} className="tb-warning" role="status">
          {WARNING_TEXT[w]}
        </div>
      ))}
      <footer className="tb-card__foot">
        <MemberDots task={task} />
        {big && <Metrics task={task} />}
        {task.attention > 0 && !task.cleanup && (
          <span className="tb-bell" title={`${task.attention} open attention item${task.attention === 1 ? '' : 's'}`}>
            <Bell size={12} aria-hidden /> {task.attention}
          </span>
        )}
        {task.cleanup && (
          <button
            type="button"
            className="tb-bell tb-bell--ask"
            title={`${task.attention} open attention item${task.attention === 1 ? '' : 's'}, one asks whether to remove the team`}
            onClick={(e) => (e.stopPropagation(), select(task.id))}
          >
            <Bell size={12} aria-hidden /> {task.attention} · Remove team?
          </button>
        )}
        <span className="ad-spacer" />
        {task.state === 'staffing' && (
          <Button
            size="sm"
            variant="primary"
            disabled={busy || !task.members.length}
            onClick={(e) => (e.stopPropagation(), void run(() => startTask(task.id)))}
          >
            Start
          </Button>
        )}
        {task.state === 'review' && (
          <Button size="sm" variant="primary" disabled={busy} onClick={(e) => (e.stopPropagation(), void run(() => closeTask(task.id, false)))}>
            Close task
          </Button>
        )}
        <Menu label={`Actions for ${task.title}`} entries={entries} />
      </footer>
    </motion.article>
  );
}
