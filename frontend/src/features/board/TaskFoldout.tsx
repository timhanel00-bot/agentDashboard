/** Canvas fold-out of a group that carries a task item: what the Tasks board shows of it. */
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { Badge, Button } from '../../ui';
import { Progress } from './Card';
import { taskOfGroup, useBoard } from './store';
import { STATE_LABEL, STATE_TONE, WARNING_TEXT } from './words';

export function TaskFoldout({ node }: { node: GraphNode }) {
  const task = useBoard((s) => taskOfGroup(s.tasks, node.id));
  if (!task) return <div className="tb-muted">No open task item.</div>;
  return (
    <div className="tb-foldout">
      <div className="tb-foldout__head">
        <Badge tone={STATE_TONE[task.state]}>{STATE_LABEL[task.state]}</Badge>
        {task.title !== node.name && <strong>{task.title}</strong>}
      </div>
      <Progress task={task} />
      {task.warnings.map((w) => (
        <div key={w} className="tb-warning">
          {WARNING_TEXT[w]}
        </div>
      ))}
      <Button size="sm" onClick={() => useDashboard.getState().openView('tasks', { task: task.id })}>
        Open in Tasks
      </Button>
    </div>
  );
}
