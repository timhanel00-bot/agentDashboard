/**
 * The side sheet of one item: its text and settings, the team, the milestones, what members
 * told the user and their open attention items, a line to the lead, and the lifecycle buttons.
 * "Open chat" and "Show on canvas" leave the board for the manual mode.
 */
import { Flag, MessageSquare, X } from 'lucide-react';
import { motion } from 'motion/react';
import { useEffect, useState } from 'react';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { useServerEvent } from '../../app/store';
import { Badge, Button, Checkbox, ErrorText, Field, Select, TextArea, TextInput } from '../../ui';
import { relativeTime, AttentionRow } from '../attention/AttentionView';
import { useAttention } from '../attention/store';
import { Metrics, MemberDots, Progress } from './Card';
import {
  cleanupTask,
  closeTask,
  deleteTask,
  patchTask,
  reopenTask,
  startTask,
  tellTask,
  unassignTask,
  useBoard,
  type TaskView,
} from './store';
import { DifficultyDots } from './Todo';
import { openChat, PRIORITY_TITLE, ratedBy, showOnCanvas, STATE_LABEL, STATE_TONE, tokensText, WARNING_TEXT } from './words';

type Message = Schemas['Message'];

const SHEET = { type: 'spring', stiffness: 320, damping: 34 } as const;

export function TaskSheet({ task }: { task: TaskView }) {
  const select = useBoard((s) => s.select);
  const [error, setError] = useState<unknown>(null);
  const run = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err);
    }
  };
  return (
    <motion.aside
      className="tb-sheet"
      aria-label="task details"
      initial={{ x: 420, opacity: 0.4 }}
      animate={{ x: 0, opacity: 1 }}
      exit={{ x: 420, opacity: 0 }}
      transition={SHEET}
    >
      <button type="button" className="tb-sheet__close" aria-label="Close details" onClick={() => select(null)}>
        <X size={16} />
      </button>
      <TextFields key={task.id} task={task} run={run} />
      <div className="tb-sheet__state">
        <Badge tone={STATE_TONE[task.state]}>{STATE_LABEL[task.state]}</Badge>
        {task.group_name && <span className="tb-muted">group {task.group_name}</span>}
        {task.origin === 'observed' && <span className="tb-muted">observed by {task.created_by_name ?? task.created_by}</span>}
      </div>
      <Progress task={task} />
      {task.warnings.map((w) => (
        <div key={w} className="tb-warning" role="status">
          {WARNING_TEXT[w]}
        </div>
      ))}
      <Settings task={task} run={run} />
      <Team task={task} />
      <Milestones task={task} />
      <ToUser task={task} />
      <Attention task={task} />
      {(task.state === 'running' || task.state === 'review' || task.state === 'staffing') && task.members.length > 0 && (
        <Tell task={task} run={run} />
      )}
      <Actions task={task} run={run} />
      <ErrorText error={error} />
    </motion.aside>
  );
}

type Run = (action: () => Promise<unknown>) => Promise<void>;

function TextFields({ task, run }: { task: TaskView; run: Run }) {
  const [title, setTitle] = useState(task.title);
  const [description, setDescription] = useState(task.description);
  // Follow changes from elsewhere (an observer wrote a description) unless the user is typing.
  const [seen, setSeen] = useState({ title: task.title, description: task.description });
  if (seen.title !== task.title || seen.description !== task.description) {
    if (title === seen.title) setTitle(task.title);
    if (description === seen.description) setDescription(task.description);
    setSeen({ title: task.title, description: task.description });
  }
  return (
    <div className="tb-sheet__texts">
      <TextInput
        aria-label="Title"
        className="tb-sheet__title"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        onBlur={() => title.trim() && title !== task.title && void run(() => patchTask(task.id, { title }))}
        onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
      />
      <TextArea
        aria-label="Description"
        placeholder="What it is for and how you will know it is done. The lead gets this text."
        rows={4}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        onBlur={() => description !== task.description && void run(() => patchTask(task.id, { description }))}
      />
    </div>
  );
}

function Settings({ task, run }: { task: TaskView; run: Run }) {
  const [limit, setLimit] = useState(task.max_agents === null ? '' : String(task.max_agents));
  return (
    <details className="tb-sheet__section" open={task.state === 'staffing' || task.state === 'todo'}>
      <summary>Settings</summary>
      <div className="tb-sheet__grid">
        <Field label="Priority" hint={task.priority_by && task.priority_by !== 'user' ? `rated by ${ratedBy(task.priority_by, task)}` : undefined}>
          <DifficultyDots
            value={task.priority}
            name="Priority"
            titles={PRIORITY_TITLE}
            onChange={(priority) => void run(() => patchTask(task.id, { priority }))}
          />
        </Field>
        <Field label="Difficulty" hint={task.difficulty_by && task.difficulty_by !== 'user' ? `rated by ${ratedBy(task.difficulty_by, task)}` : undefined}>
          <DifficultyDots value={task.difficulty} onChange={(difficulty) => void run(() => patchTask(task.id, { difficulty }))} />
        </Field>
        <Field label="Max agents" hint="Agents spawning beyond it are refused; you are only warned.">
          {(id) => (
            <TextInput
              id={id}
              type="number"
              min={1}
              max={64}
              placeholder="no limit"
              value={limit}
              onChange={(e) => setLimit(e.target.value)}
              onBlur={() => {
                const max_agents = limit.trim() ? Math.max(1, Math.round(Number(limit))) : null;
                if (max_agents !== task.max_agents) void run(() => patchTask(task.id, { max_agents }));
              }}
            />
          )}
        </Field>
        <Field label="Lead">
          {(id) => (
            <Select
              id={id}
              value={task.lead_pin ?? ''}
              onChange={(e) => void run(() => patchTask(task.id, { lead_pin: e.target.value || null }))}
              options={[
                { value: '', label: 'Automatic (highest rank)' },
                ...task.members.map((m) => ({ value: m.id, label: `${m.name} (${m.tier})` })),
              ]}
            />
          )}
        </Field>
        <Checkbox
          label="Start once it has an agent"
          checked={task.autostart}
          onChange={(autostart) => void run(() => patchTask(task.id, { autostart }))}
        />
      </div>
    </details>
  );
}

function Team({ task }: { task: TaskView }) {
  const titles = useBoard((s) => s.tasks);
  if (!task.members.length) return null;
  return (
    <section className="tb-sheet__section">
      <h4>
        Team <MemberDots task={task} /> <Metrics task={task} />
      </h4>
      <p className="tb-muted tb-tokens">{tokensText(task.metrics)}</p>
      <ul className="tb-team">
        {task.members.map((m) => (
          <li key={m.id}>
            <span className="tb-dot" style={{ background: `var(--state-${m.state}, var(--color-text-faint))` }} />
            <span className="tb-team__name">
              {m.name}
              {m.lead && <Flag size={12} aria-label="lead" className="tb-team__lead" />}
            </span>
            <span className="tb-muted">
              {m.state} · {m.tier}
              {m.role !== 'plain' && ` · ${m.role}`}
              {m.other_tasks.length > 0 &&
                ` · also in ${m.other_tasks.map((id) => titles[id]?.title ?? id).join(', ')}`}
            </span>
            <span className="ad-spacer" />
            {task.project && (
              <>
                <Button size="sm" variant="ghost" onClick={() => void openChat(task.project!, m.id)}>
                  Open chat
                </Button>
                <Button size="sm" variant="ghost" onClick={() => void showOnCanvas(task.project!, { id: m.id, parent: task.group })}>
                  Show on canvas
                </Button>
              </>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Milestones({ task }: { task: TaskView }) {
  if (!task.milestones.length) return null;
  const names = Object.fromEntries(task.members.map((m) => [m.id, m.name]));
  return (
    <section className="tb-sheet__section">
      <h4>Milestones</h4>
      <ol className="tb-timeline">
        {[...task.milestones].reverse().map((m) => (
          <li key={m.id}>
            <span className="tb-timeline__text">{m.text}</span>
            <span className="tb-muted">
              {m.percent !== null && m.percent !== undefined && `${m.percent}% · `}
              {m.by === 'user' ? 'you' : (names[m.by] ?? (m.by === task.created_by ? task.created_by_name : null) ?? m.by)} ·{' '}
              {relativeTime(m.at)}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

/** The latest messages members sent the user. */
function ToUser({ task }: { task: TaskView }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const ids = task.members.map((m) => m.id).join(',');
  const load = () => {
    if (!task.project || !ids) return;
    const members = new Set(ids.split(','));
    unwrap(api.GET('/api/messages', { params: { query: { project: task.project, limit: 300 } } }))
      .then((rows) => setMessages(rows.filter((m) => members.has(m.sender) && m.recipients.includes('user')).slice(-5)))
      .catch(() => setMessages([]));
  };
  useEffect(load, [task.project, ids]);
  useServerEvent('message', (e) => {
    const m = e.data as Message;
    if (m?.recipients?.includes('user') && ids.split(',').includes(m.sender)) load();
  });
  if (!messages.length) return null;
  const names = Object.fromEntries(task.members.map((m) => [m.id, m.name]));
  return (
    <section className="tb-sheet__section">
      <h4>
        <MessageSquare size={13} aria-hidden /> To you
      </h4>
      <ul className="tb-messages">
        {[...messages].reverse().map((m) => (
          <li key={m.id}>
            <span className="tb-muted">
              {names[m.sender] ?? m.sender} · {relativeTime(m.created_at)}
            </span>
            <div className="tb-messages__body">{m.body}</div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Attention({ task }: { task: TaskView }) {
  const items = useAttention((s) => s.items);
  const loaded = useAttention((s) => s.loaded);
  useEffect(() => {
    if (!loaded) void useAttention.getState().load();
  }, [loaded]);
  const names = Object.fromEntries(task.members.map((m) => [m.id, m.name]));
  // The question whether to remove the team may come from an observer outside the team.
  const asks = task.cleanup?.attention;
  const open = Object.values(items).filter((i) => !i.resolved_at && (i.agent in names || i.id === asks));
  if (!open.length) return null;
  return (
    <section className="tb-sheet__section">
      <h4>Needs you</h4>
      <ul className="ad-attention">
        {open.map((item) => (
          <AttentionRow key={item.id} item={item} agentName={names[item.agent]} />
        ))}
      </ul>
    </section>
  );
}

function Tell({ task, run }: { task: TaskView; run: Run }) {
  const [text, setText] = useState('');
  const lead = task.members.find((m) => m.lead);
  const send = () =>
    text.trim() &&
    void run(async () => {
      await tellTask(task.id, text);
      setText('');
    });
  return (
    <section className="tb-sheet__section">
      <h4>Tell the lead{lead ? ` (${lead.name})` : ''}</h4>
      <TextArea
        aria-label="Message to the lead"
        rows={2}
        placeholder="Steer the work: a hint, a correction, a new priority. Ctrl+Enter sends."
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && (e.ctrlKey || e.metaKey) && send()}
      />
      <Button size="sm" disabled={!text.trim()} onClick={send}>
        Send
      </Button>
    </section>
  );
}

function Actions({ task, run }: { task: TaskView; run: Run }) {
  const select = useBoard((s) => s.select);
  const [stop, setStop] = useState(false);
  const [remove, setRemove] = useState(false);
  const [withGroup, setWithGroup] = useState(false);
  return (
    <section className="tb-sheet__section tb-sheet__actions">
      {task.state === 'staffing' && (
        <Button variant="primary" disabled={!task.members.length} onClick={() => void run(() => startTask(task.id))}>
          Start
        </Button>
      )}
      {(task.state === 'running' || task.state === 'review') && (
        <div className="tb-sheet__row">
          <Button
            variant="primary"
            onClick={() => void run(() => (remove ? cleanupTask(task.id) : closeTask(task.id, stop)))}
          >
            Close task
          </Button>
          <Checkbox
            label="Stop its agents (those in no other open task)"
            checked={stop && !remove}
            disabled={remove}
            onChange={setStop}
          />
          <Checkbox
            label="Remove its team: agents, group and channels (not those in another open task)"
            checked={remove}
            onChange={setRemove}
          />
        </div>
      )}
      {(task.state === 'review' || task.state === 'done') && (
        <Button onClick={() => void run(() => reopenTask(task.id))}>Reopen</Button>
      )}
      {task.state === 'staffing' && <Button onClick={() => void run(() => unassignTask(task.id))}>Back to To do</Button>}
      <div className="tb-sheet__row">
        <Button
          variant="danger"
          onClick={() =>
            void run(async () => {
              if (await deleteTask(task.id, withGroup)) select(null);
            })
          }
        >
          Delete
        </Button>
        {task.group && (
          <Checkbox label="With its group and everything inside" checked={withGroup} onChange={setWithGroup} />
        )}
      </div>
    </section>
  );
}
