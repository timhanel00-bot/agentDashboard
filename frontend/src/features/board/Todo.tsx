/**
 * The left column: "To do" (quick add and the unassigned items, dragged onto a project's lane)
 * and "Agents" (the palette's presets, dragged onto a task card).
 */
import { Bot, ChevronDown, ChevronRight, GripVertical } from 'lucide-react';
import { useState, type DragEvent } from 'react';
import { Button, ErrorText, Field, TextArea, TextInput } from '../../ui';
import { presetColour, PresetIcon } from '../canvas/icons';
import { PaletteItem, startDrag } from '../palette/Palette';
import { BLANK_MIME, PRESET_MIME, type Preset } from '../palette/presets';
import { Menu, type MenuEntry } from './Menu';
import { Ratings } from './Ratings';
import { assignTask, createTask, deleteTask, moveTask, TASK_MIME, useBoard, type BoardProject, type TaskView } from './store';
import { DIFFICULTY_TITLE, openAddAgent, PRIORITY_TITLE } from './words';

/** Five dots: click one to set the rating (difficulty unless named), the lit one again to clear it. */
export function DifficultyDots({
  value,
  onChange,
  name = 'Difficulty',
  titles = DIFFICULTY_TITLE,
}: {
  value: number | null;
  onChange?: (value: number | null) => void;
  name?: string;
  titles?: string[];
}) {
  return (
    <span className="tb-difficulty" data-kind={name.toLowerCase()} role={onChange ? 'radiogroup' : undefined} aria-label={name.toLowerCase()}>
      {[1, 2, 3, 4, 5].map((n) =>
        onChange ? (
          <button
            key={n}
            type="button"
            role="radio"
            aria-checked={value === n}
            aria-label={`${name} ${n}: ${titles[n]}`}
            title={titles[n]}
            className="tb-difficulty__dot"
            data-on={(value ?? 0) >= n || undefined}
            onClick={(e) => {
              e.stopPropagation();
              onChange(value === n ? null : n);
            }}
          />
        ) : (
          <span key={n} className="tb-difficulty__dot" data-on={(value ?? 0) >= n || undefined} />
        ),
      )}
    </span>
  );
}

function QuickAdd() {
  const [title, setTitle] = useState('');
  const [more, setMore] = useState(false);
  const [description, setDescription] = useState('');
  const [difficulty, setDifficulty] = useState<number | null>(null);
  const [priority, setPriority] = useState<number | null>(null);
  const [limit, setLimit] = useState('');
  const [error, setError] = useState<unknown>(null);
  const add = async () => {
    if (!title.trim()) return;
    setError(null);
    try {
      await createTask({
        title: title.trim(),
        description,
        difficulty,
        priority,
        max_agents: limit.trim() ? Math.max(1, Math.round(Number(limit))) : null,
        autostart: true,
      });
      setTitle('');
      setDescription('');
      setDifficulty(null);
      setLimit('');
      setMore(false);
    } catch (err) {
      setError(err);
    }
  };
  return (
    <div className="tb-quick">
      <div className="tb-quick__row">
        <TextInput
          aria-label="New to-do"
          placeholder="New to-do… (Enter adds)"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && void add()}
        />
        <button
          type="button"
          className="tb-quick__more"
          aria-expanded={more}
          aria-label="More fields"
          title="Description, priority, difficulty, agent limit"
          onClick={() => setMore((m) => !m)}
        >
          {more ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>
      </div>
      {more && (
        <div className="tb-quick__fields">
          <TextArea
            aria-label="Description"
            rows={3}
            placeholder="What it is for; the lead gets this text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
          <div className="tb-quick__row">
            <Field label="Priority">
              <DifficultyDots value={priority} onChange={setPriority} name="Priority" titles={PRIORITY_TITLE} />
            </Field>
            <Field label="Difficulty">
              <DifficultyDots value={difficulty} onChange={setDifficulty} />
            </Field>
            <Field label="Max agents">
              {(id) => (
                <TextInput id={id} type="number" min={1} max={64} placeholder="none" value={limit} onChange={(e) => setLimit(e.target.value)} />
              )}
            </Field>
          </div>
          <Button size="sm" variant="primary" disabled={!title.trim()} onClick={() => void add()}>
            Add to-do
          </Button>
        </div>
      )}
      <ErrorText error={error} />
    </div>
  );
}

function TodoRow({ task, projects, ordered }: { task: TaskView; projects: BoardProject[]; ordered: TaskView[] }) {
  const select = useBoard((s) => s.select);
  const dragging = useBoard((s) => s.dragging);
  const [side, setSide] = useState<'before' | 'after' | null>(null);
  // Another to-do dragged onto this one: it moves above or below (by the pointer's half).
  const isMove = (e: DragEvent) => e.dataTransfer.types.includes(TASK_MIME) && dragging !== null && dragging !== task.id;
  const selected = useBoard((s) => s.selected === task.id);
  const setDragging = useBoard((s) => s.setDragging);
  const fail = (error: unknown) => useBoard.setState({ error });
  const was = projects.find((p) => p.id === task.project);
  const entries: MenuEntry[] = [
    { heading: 'Assign to' },
    ...projects.map((p) => ({
      id: `p-${p.id}`,
      label: `Assign to ${p.name}`,
      onSelect: () => void assignTask(task.id, { project: p.id }).catch(fail),
    })),
    ...(projects.some((p) => p.groups.length) ? [{ heading: 'Adopt a group' }] : []),
    ...projects.flatMap((p) =>
      p.groups.map((g) => ({
        id: `g-${g.id}`,
        label: `${g.name} (${p.name})`,
        onSelect: () => void assignTask(task.id, { group: g.id }).catch(fail),
      })),
    ),
    { heading: 'Item' },
    { id: 'delete', label: 'Delete', danger: true, onSelect: () => void deleteTask(task.id, false).catch(fail) },
  ];
  return (
    <li
      className="tb-todo"
      data-selected={selected || undefined}
      data-drop={side ?? undefined}
      onDragOver={(e) => {
        if (!isMove(e)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const box = e.currentTarget.getBoundingClientRect();
        setSide(e.clientY > box.top + box.height / 2 ? 'after' : 'before');
      }}
      onDragLeave={() => setSide(null)}
      onDrop={(e) => {
        const after = side === 'after';
        setSide(null);
        if (!isMove(e) || !dragging) return;
        e.preventDefault();
        const id = dragging;
        setDragging(null);
        void moveTask(ordered, id, task.id, after).catch(fail);
      }}
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData(TASK_MIME, task.id);
        e.dataTransfer.setData('text/plain', task.title);
        e.dataTransfer.effectAllowed = 'move';
        setDragging(task.id);
      }}
      onDragEnd={() => setDragging(null)}
    >
      <GripVertical size={14} className="tb-todo__grip" aria-hidden />
      <button type="button" className="tb-todo__title" onClick={() => select(task.id)} title="Drag onto a project, or onto another to-do to reorder">
        {task.title}
        {was && <span className="tb-muted"> · was in {was.name}</span>}
      </button>
      <Ratings task={task} />
      <Menu label={`Actions for ${task.title}`} entries={entries} />
    </li>
  );
}

export function TodoColumn({ tasks, projects }: { tasks: TaskView[]; projects: BoardProject[] }) {
  const todo = tasks.filter((t) => t.state === 'todo');
  return (
    <section className="tb-side__section tb-side__todo" aria-label="To do">
      <h3 className="tb-side__title">To do</h3>
      <QuickAdd />
      {todo.length ? (
        <ul className="tb-todos">
          {todo.map((t) => (
            <TodoRow key={t.id} task={t} projects={projects} ordered={todo} />
          ))}
        </ul>
      ) : (
        <div className="tb-muted tb-side__hint">Write what you want done; drag it onto a project to start.</div>
      )}
    </section>
  );
}

export function AgentsColumn({ presets }: { presets: Preset[] }) {
  const selected = useBoard((s) => (s.selected ? s.tasks[s.selected] : undefined));
  const [note, setNote] = useState<string | null>(null);
  const add = (preset: Preset | null) => {
    if (selected?.group && selected.state !== 'done') {
      setNote(null);
      void openAddAgent(selected, preset);
    } else setNote('Drag it onto a task card, or open a card and click again.');
  };
  const hint = 'Drag onto a task card; a click adds it to the task open on the right.';
  return (
    <section className="tb-side__section tb-side__agents" aria-label="Agents">
      <h3 className="tb-side__title">Agents</h3>
      <div className="ad-palette__list tb-side__presets" role="list">
        {presets.map((p) => (
          <PaletteItem
            key={p.id}
            title={p.name}
            description={p.description}
            colour={presetColour(p.colour)}
            icon={<PresetIcon name={p.icon} preset={p.id} logo={p.logo} />}
            hint={hint}
            onDragStart={(e) => startDrag(e, PRESET_MIME, p.id)}
            onActivate={() => add(p)}
          />
        ))}
        <PaletteItem
          title="Blank agent"
          description="Configure everything yourself"
          colour="var(--color-text-muted)"
          icon={<Bot size={16} strokeWidth={1.75} />}
          hint={hint}
          onDragStart={(e) => startDrag(e, BLANK_MIME, 'blank')}
          onActivate={() => add(null)}
        />
      </div>
      {note && <div className="tb-muted tb-side__hint">{note}</div>}
    </section>
  );
}
