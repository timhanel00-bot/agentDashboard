/** What the board says in words: states, warnings, and leaving the board for the canvas. */
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { useCanvas } from '../canvas/canvasStore';
import { freeSlot } from '../canvas/model';
import { openCreateFromPreset, type Preset } from '../palette/presets';
import { compact } from './size';
import { joinedTask, useBoard, type TaskState, type TaskView } from './store';

export const STATE_LABEL: Record<TaskState, string> = {
  todo: 'To do',
  staffing: 'Staffing',
  running: 'Running',
  review: 'Review',
  done: 'Done',
};

export const STATE_TONE: Record<TaskState, 'neutral' | 'accent' | 'warning' | 'success'> = {
  todo: 'neutral',
  staffing: 'neutral',
  running: 'accent',
  review: 'warning',
  done: 'success',
};

export const WARNING_TEXT: Record<TaskView['warnings'][number], string> = {
  no_agents: 'No agents yet: drop a preset on it',
  no_lead: 'Nobody can lead the others: no manager or coordinator among them',
  over_limit: 'More agents than its limit',
  lead_stopped: 'Its lead is not running',
};

/**
 * The token estimates in words (`board/tokens.py`): the read number alone, "~1.2M read", reads as
 * consumption; this says what it is.
 */
export function tokensText({ calls, tokens_new, tokens }: TaskView['metrics']): string {
  return (
    `${calls} model ${calls === 1 ? 'call' : 'calls'} · ~${compact(tokens_new)} new · ~${compact(tokens)} read ` +
    '(each call reads the whole context again; an estimate, not a bill)'
  );
}

export const DIFFICULTY_TITLE = ['', 'Small', 'Modest', 'Medium', 'Large', 'Very large'];
export const PRIORITY_TITLE = ['', 'Low', 'Normal', 'Raised', 'High', 'Urgent'];

/** Who set a rating, in words: "you", the agent's name, or "an agent". */
export function ratedBy(by: string | null | undefined, task?: TaskView): string {
  if (!by) return '';
  if (by === 'user') return 'you';
  const member = task?.members.find((m) => m.id === by);
  if (member) return member.name;
  return task?.created_by === by && task.created_by_name ? task.created_by_name : 'an agent';
}

/**
 * Open the create dialog for a new member of the item: in its group and project, filled from
 * the preset (null: a blank agent). Once the dialog created it, the item learns of it.
 */
export async function openAddAgent(task: TaskView, preset: Preset | null): Promise<void> {
  if (!task.project || !task.group) return;
  // The canvas knows only the project it shows: names and free slots come from the server.
  const network = await unwrap(api.GET('/api/network', { params: { query: { project: task.project } } }));
  const nodes = network.nodes as GraphNode[];
  const at = { parent: task.group, position: freeSlot(nodes, task.group), project: task.project };
  const onCreated = (node: GraphNode) =>
    void joinedTask(task.id, node.id).catch((error: unknown) => useBoard.setState({ error }));
  if (preset) openCreateFromPreset(preset, at, { taken: nodes.map((n) => n.name), onCreated });
  else useDashboard.getState().openCreateAgent(at, onCreated);
}

/** Leave the board for a project's canvas (the manual mode), optionally showing a node. */
export async function showOnCanvas(project: string, node?: { id: string; parent?: string | null }): Promise<void> {
  const store = useDashboard.getState();
  store.openArea(null);
  await store.setProject(project);
  if (!node) return;
  const parent = node.parent ?? null;
  const nodes = useDashboard.getState().nodes;
  const grand = parent ? (nodes[parent]?.parent ?? null) : null;
  useCanvas.getState().enter(parent, grand);
  useDashboard.getState().select(node.id);
}

/** Open a member's chat in its project. */
export async function openChat(project: string, agent: string): Promise<void> {
  await showOnCanvas(project);
  useDashboard.getState().openView('chat', { agent });
}
