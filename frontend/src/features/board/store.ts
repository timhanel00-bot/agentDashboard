/**
 * The Tasks board's state (PLAN.md 11.17): `GET /api/board`, kept current by `board.updated`
 * (a whole TaskView) and `board.deleted` events, and the API calls of the view. Loaded once the
 * event stream is open, also while the view is closed: the canvas shows task fold-outs.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { ServerEvent } from '../../api/events';
import type { Schemas } from '../../api/types';
import { confirmed } from '../../app/confirmed';

export type TaskView = Schemas['TaskView'];
export type TaskMember = Schemas['TaskMember'];
export type BoardProject = Schemas['BoardProject'];
export type TaskPatch = Schemas['TaskPatch'];
export type TaskState = TaskView['state'];

/** Drag payload of a to-do (its id). */
export const TASK_MIME = 'application/x-agentdashboard-task';

interface BoardState {
  tasks: Record<string, TaskView>;
  projects: BoardProject[];
  loaded: boolean;
  error: unknown;
  /** The item shown in the sheet. */
  selected: string | null;
  /** The to-do being dragged: lanes show their free groups while it is. */
  dragging: string | null;
  load(): Promise<void>;
  apply(event: ServerEvent): void;
  put(view: TaskView): TaskView;
  select(id: string | null): void;
  setDragging(id: string | null): void;
}

let loading: Promise<void> | null = null;

export const useBoard = create<BoardState>()((set, get) => ({
  tasks: {},
  projects: [],
  loaded: false,
  error: null,
  selected: null,
  dragging: null,
  load() {
    // One request at a time; events that arrive meanwhile are applied on top.
    loading ??= unwrap(api.GET('/api/board'))
      .then((board) => {
        set({
          tasks: Object.fromEntries(board.tasks.map((t) => [t.id, t])),
          projects: board.projects,
          loaded: true,
          error: null,
        });
      })
      .catch((error: unknown) => set({ error, loaded: true }))
      .finally(() => {
        loading = null;
      });
    return loading;
  },
  apply(event) {
    if (event.type === 'board.updated') {
      get().put(event.data as TaskView);
    } else if (event.type === 'board.deleted') {
      const { id } = event.data as { id: string };
      set((s) => {
        const tasks = { ...s.tasks };
        delete tasks[id];
        return { tasks, selected: s.selected === id ? null : s.selected };
      });
    }
  },
  put(view) {
    set((s) => ({ tasks: { ...s.tasks, [view.id]: view } }));
    return view;
  },
  select(selected) {
    set({ selected });
  },
  setDragging(dragging) {
    set({ dragging });
  },
}));

const put = (view: TaskView) => useBoard.getState().put(view);
const path = (id: string) => ({ params: { path: { task_id: id } } });

export const isOpen = (t: TaskView) => t.state !== 'done';

/** The open item a group carries, if any. */
export function taskOfGroup(tasks: Record<string, TaskView>, group: string): TaskView | undefined {
  return Object.values(tasks).find((t) => t.group === group && isOpen(t));
}

/** Items that need the user: waiting for review, or a member with an open attention item. */
export function needsUser(t: TaskView): boolean {
  return t.state === 'review' || (isOpen(t) && t.attention > 0);
}

export async function createTask(body: Schemas['TaskCreate']): Promise<TaskView> {
  return put(await unwrap(api.POST('/api/board/tasks', { body })));
}

export async function patchTask(id: string, body: TaskPatch): Promise<TaskView> {
  return put(await unwrap(api.PATCH('/api/board/tasks/{task_id}', { ...path(id), body })));
}

export async function assignTask(id: string, target: { project?: string; group?: string }): Promise<TaskView> {
  const view = put(await unwrap(api.POST('/api/board/tasks/{task_id}/assign', { ...path(id), body: target })));
  void useBoard.getState().load(); // the lane's free groups changed
  return view;
}

export async function unassignTask(id: string): Promise<TaskView> {
  const view = put(await unwrap(api.POST('/api/board/tasks/{task_id}/unassign', path(id))));
  void useBoard.getState().load();
  return view;
}

export async function startTask(id: string): Promise<TaskView> {
  return put(await unwrap(api.POST('/api/board/tasks/{task_id}/start', path(id))));
}

export async function joinedTask(id: string, agent: string): Promise<TaskView> {
  return put(await unwrap(api.POST('/api/board/tasks/{task_id}/joined', { ...path(id), body: { agent } })));
}

export async function tellTask(id: string, text: string): Promise<TaskView> {
  return put(await unwrap(api.POST('/api/board/tasks/{task_id}/tell', { ...path(id), body: { text } })));
}

export async function closeTask(id: string, stopAgents: boolean): Promise<TaskView> {
  return put(
    await unwrap(api.POST('/api/board/tasks/{task_id}/close', { ...path(id), body: { stop_agents: stopAgents } })),
  );
}

/**
 * Close the item and remove its team (agents, group, channels). The server asks first (409
 * `needs_confirm`) when nobody asked the user yet or the team changed since. Null: declined.
 */
export async function cleanupTask(id: string): Promise<TaskView | null> {
  const done = await confirmed('Remove the team?', 'Remove team', (confirm) =>
    unwrap(api.POST('/api/board/tasks/{task_id}/cleanup', { ...path(id), body: { confirm } })),
  );
  return done && put(done.task);
}

export async function reopenTask(id: string): Promise<TaskView> {
  return put(await unwrap(api.POST('/api/board/tasks/{task_id}/reopen', path(id))));
}

/** Reopen the task if it is in review or done, then start its agents that do not run. */
export async function continueTask(id: string): Promise<TaskView> {
  return put(await unwrap(api.POST('/api/board/tasks/{task_id}/resume', path(id))));
}

/**
 * The order value that puts `id` before (or after) `target` among `ordered` (sorted by order):
 * halfway between the neighbours, so only the moved item changes.
 */
export function orderAt(ordered: TaskView[], id: string, target: string, after: boolean): number | null {
  const rest = ordered.filter((t) => t.id !== id);
  const index = rest.findIndex((t) => t.id === target);
  if (index < 0) return null;
  const at = after ? index + 1 : index;
  const before = rest[at - 1]?.order;
  const next = rest[at]?.order;
  if (before === undefined && next === undefined) return null;
  if (before === undefined) return next! - 1;
  if (next === undefined) return before + 1;
  return (before + next) / 2;
}

export async function moveTask(ordered: TaskView[], id: string, target: string, after: boolean): Promise<void> {
  const order = orderAt(ordered, id, target, after);
  if (order === null || id === target) return;
  useBoard.setState((s) => ({ tasks: { ...s.tasks, [id]: { ...s.tasks[id], order } } })); // at once
  await patchTask(id, { order });
}

export type LogEntry = Schemas['LogEntry'];
export type LogPage = Schemas['LogPage'];

/** The log book, newest completion first; `q` is a regular expression (the server says if not). */
export async function fetchLog(query: { project?: string; q?: string; limit?: number; offset?: number }): Promise<LogPage> {
  return unwrap(api.GET('/api/board/log', { params: { query } }));
}

export async function forgetLogEntry(id: string): Promise<void> {
  await unwrap(api.DELETE('/api/board/log/{entry_id}', { params: { path: { entry_id: id } } }));
}

export async function trackGroup(group: string): Promise<TaskView> {
  const view = put(await unwrap(api.POST('/api/board/track', { body: { group } })));
  void useBoard.getState().load();
  return view;
}

/** Delete an item; with its group after the server's confirmation question. False: declined. */
export async function deleteTask(id: string, deleteGroup: boolean): Promise<boolean> {
  const done = await confirmed('Delete the group too?', 'Delete', (confirm) =>
    unwrap(
      api.DELETE('/api/board/tasks/{task_id}', {
        params: { path: { task_id: id }, query: { delete_group: deleteGroup, confirm } },
      }),
    ),
  );
  if (done === null) return false;
  useBoard.getState().apply({ type: 'board.deleted', ts: '', data: { id } });
  void useBoard.getState().load();
  return true;
}
