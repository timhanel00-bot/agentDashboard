/**
 * Priority and difficulty of an item, on its card and in the To do list: visible without opening
 * it, and changed with a click. The user or an agent with tasks.observe (the orchestrator) rates;
 * what the user set no agent changes, so a dashed outline marks an agent's rating.
 */
import { Flag } from 'lucide-react';
import { Menu, type MenuEntry } from './Menu';
import { patchTask, useBoard, type TaskView } from './store';
import { DIFFICULTY_TITLE, PRIORITY_TITLE, ratedBy } from './words';

type Kind = 'priority' | 'difficulty';

const LABEL: Record<Kind, string> = { priority: 'Priority', difficulty: 'Difficulty' };
const TITLES: Record<Kind, string[]> = { priority: PRIORITY_TITLE, difficulty: DIFFICULTY_TITLE };

function Chip({ kind, value }: { kind: Kind; value: number | null }) {
  if (kind === 'priority') {
    return (
      <>
        <Flag size={11} aria-hidden />
        {value ? PRIORITY_TITLE[value] : 'Priority'}
      </>
    );
  }
  return (
    <span className="tb-difficulty" aria-hidden>
      {[1, 2, 3, 4, 5].map((n) => (
        <span key={n} className="tb-difficulty__dot" data-on={(value ?? 0) >= n || undefined} />
      ))}
    </span>
  );
}

function Rating({ task, kind, editable }: { task: TaskView; kind: Kind; editable: boolean }) {
  const value = task[kind];
  const by = task[`${kind}_by`];
  const titles = TITLES[kind];
  const tip = value
    ? `${LABEL[kind]} ${value} of 5: ${titles[value]}, rated by ${ratedBy(by, task)}`
    : `${LABEL[kind]}: not rated yet`;
  const chip = (
    <span
      className="tb-rating"
      data-kind={kind}
      data-level={value ?? undefined}
      data-agent={(by && by !== 'user') || undefined}
      data-empty={value ? undefined : ''}
    >
      <Chip kind={kind} value={value} />
    </span>
  );
  if (!editable) return <span title={tip}>{chip}</span>;
  const set = (next: number | null) =>
    void patchTask(task.id, { [kind]: next }).catch((error: unknown) => useBoard.setState({ error }));
  const entries: MenuEntry[] = [
    { heading: LABEL[kind] },
    ...[5, 4, 3, 2, 1].map((n) => ({
      id: `${kind}-${n}`,
      label: `${n} · ${titles[n]}${value === n ? ' ✓' : ''}`,
      onSelect: () => set(n),
    })),
    ...(value ? [{ id: `${kind}-clear`, label: 'Not rated', onSelect: () => set(null) }] : []),
  ];
  return (
    <Menu
      label={`${LABEL[kind]} of ${task.title}`}
      title={`${tip}. Click to change.`}
      className="tb-rating-button"
      icon={chip}
      entries={entries}
    />
  );
}

export function Ratings({ task, editable = true }: { task: TaskView; editable?: boolean }) {
  return (
    <span className="tb-ratings">
      <Rating task={task} kind="priority" editable={editable} />
      <Rating task={task} kind="difficulty" editable={editable} />
    </span>
  );
}
