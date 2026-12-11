/**
 * Tasks feature (PLAN.md 11.17): the full-screen Tasks view with its badge, and on the canvas a
 * "Task" fold-out and actions on groups. The canvas evaluates `when` while it renders, so the
 * fold-out and the actions are registered again whenever the set of groups carrying an item
 * changes: the registries' subscribers then render with the new answer.
 */
import { useEffect } from 'react';
import { registerNodeAction, registerNodeFoldout, registerView } from '../../app/registry';
import { onEvent, useDashboard } from '../../app/store';
import { BoardView } from './BoardView';
import { needsUser, taskOfGroup, trackGroup, useBoard } from './store';
import { TaskFoldout } from './TaskFoldout';
import './board.css';

function TasksBadge() {
  const connection = useDashboard((s) => s.connection);
  useEffect(() => {
    if (connection === 'open') void useBoard.getState().load();
  }, [connection]);
  const count = useBoard((s) => Object.values(s.tasks).filter(needsUser).length);
  if (!count) return null;
  return (
    <span className="ad-attention-count" aria-label={`${count} tasks need you`} title="Tasks waiting for your review or with open attention items">
      {count}
    </span>
  );
}

registerView({
  id: 'tasks',
  title: 'Tasks',
  placement: 'fullscreen',
  zone: 'area',
  order: 50,
  badge: TasksBadge,
  component: BoardView,
});

onEvent('board', (event) => useBoard.getState().apply(event));

const carries = (id: string) => Boolean(taskOfGroup(useBoard.getState().tasks, id));

function registerCanvasHooks() {
  registerNodeFoldout({ id: 'task', title: 'Task', order: 20, kinds: ['group'], when: (n) => carries(n.id), component: TaskFoldout });
  registerNodeAction({
    id: 'open-task',
    label: 'Open task',
    order: 30,
    kinds: ['group'],
    when: (n) => carries(n.id),
    run: (n, ctx) => ctx.openView('tasks', { task: taskOfGroup(useBoard.getState().tasks, n.id)?.id }),
  });
  registerNodeAction({
    id: 'track-task',
    label: 'Track as task',
    order: 30,
    kinds: ['group'],
    when: (n) => !carries(n.id),
    run: async (n, ctx) => {
      const task = await trackGroup(n.id);
      ctx.openView('tasks', { task: task.id });
    },
  });
}

const carriedKey = () =>
  Object.values(useBoard.getState().tasks)
    .filter((t) => t.group && t.state !== 'done')
    .map((t) => t.group)
    .sort()
    .join(',');

registerCanvasHooks();
let carried = carriedKey();
useBoard.subscribe(() => {
  const next = carriedKey();
  if (next === carried) return;
  carried = next;
  registerCanvasHooks();
});
