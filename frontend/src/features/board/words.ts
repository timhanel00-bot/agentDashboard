/** What the board says in words: states, warnings, and leaving the board for the canvas. */
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { useCanvas } from '../canvas/canvasStore';
import { freeSlot } from '../canvas/model';
import { instantiatePreset, type Preset } from '../palette/presets';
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

export const TOKENS_TITLE =
  'Estimate of the tokens the members’ models read (each model call re-reads its context). ' +
  'Not a bill: output, caching and identical calls are not told apart.';

export const DIFFICULTY_TITLE = ['', 'Small', 'Modest', 'Medium', 'Large', 'Very large'];

/**
 * Add a member to the item, in its group and project. A preset creates the agent at once, as a
 * drop on the canvas does; a blank agent opens the create dialog. Either way the item learns of
 * the new agent afterwards.
 */
export async function openAddAgent(task: TaskView, preset: Preset | null): Promise<void> {
  if (!task.project || !task.group) return;
  // The canvas knows only the project it shows: the free slot comes from the server.
  const network = await unwrap(api.GET('/api/network', { params: { query: { project: task.project } } }));
  const at = { parent: task.group, position: freeSlot(network.nodes as GraphNode[], task.group), project: task.project };
  const joined = (node: GraphNode) =>
    void joinedTask(task.id, node.id).catch((error: unknown) => useBoard.setState({ error }));
  if (!preset) return useDashboard.getState().openCreateAgent(at, joined);
  try {
    joined(await instantiatePreset(preset.id, at));
  } catch (error) {
    useBoard.setState({ error });
  }
}

/** Leave the board for a project's canvas (the manual mode), optionally showing a node. */
export async function showOnCanvas(project: string, node?: { id: string; parent?: string | null }): Promise<void> {
  const store = useDashboard.getState();
  store.closeView();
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
