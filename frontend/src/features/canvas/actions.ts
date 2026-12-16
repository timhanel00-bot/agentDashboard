/** Graph changes the canvas makes, all through the WP-0 graph endpoints. */
import { api, unwrap } from '../../api/client';
import type { Endpoint, GraphNode, NodePatch } from '../../api/types';
import { confirmed } from '../../app/confirmed';
import { useDashboard } from '../../app/store';
import { confirmAction } from '../../ui';
import { asksAtCreation, instantiatePreset, openCreateFromPreset, usePresets } from '../palette/presets';
import { deletionRoots, describeDeletion } from './selection';
import { withChannel, type ConnectionPlan, type PaletteDropAction, type PortMerge, type Scope, type XY } from './model';

const round = (p: XY): XY => ({ x: Math.round(p.x), y: Math.round(p.y) });

export function savePosition(id: string, position: XY) {
  return unwrap(
    api.PATCH('/api/nodes/{node_id}', {
      params: { path: { node_id: id } },
      body: { position: round(position) },
    }),
  );
}

/** Moving a node can take it out of the scope of a compute bridge it has open: ask first. */
export async function confirmedMove<T>(request: (closeBridges: boolean) => Promise<T>): Promise<T | null> {
  const result = await confirmed('Move and close bridges?', 'Move', request);
  // Declined: the canvas goes back to what is stored.
  if (result === null) await useDashboard.getState().loadNetwork();
  return result;
}

export function stackNode(id: string, target: string) {
  return confirmedMove((close_bridges) =>
    unwrap(
      api.POST('/api/nodes/{node_id}/stack', {
        params: { path: { node_id: id } },
        body: { target, close_bridges },
      }),
    ),
  );
}

export function moveNode(id: string, parent: Scope, position?: XY) {
  return confirmedMove((close_bridges) =>
    unwrap(
      api.POST('/api/nodes/{node_id}/move', {
        params: { path: { node_id: id } },
        body: { parent, position: position ? round(position) : null, close_bridges },
      }),
    ),
  );
}

export function createEdge(scope: Scope, a: Endpoint, b: Endpoint, channel: string | null = null) {
  return unwrap(api.POST('/api/edges', { body: { scope, a, b, channel } }));
}

/**
 * Create the edges of a drawn connection (`planConnection`), outermost first. The first edge
 * makes the channel unless the plan fixes one. If a later edge fails, the edges made so far are
 * removed again, so a failed connection leaves nothing behind.
 */
export async function applyConnection(plan: ConnectionPlan): Promise<void> {
  const made: string[] = [];
  let channel = plan.channel;
  try {
    for (const step of plan.steps) {
      const s = channel ? withChannel(step, channel) : step;
      const edge = await createEdge(s.scope, s.a, s.b, channel);
      made.push(edge.id);
      channel = edge.channel;
    }
  } catch (err) {
    for (const id of made.reverse()) await deleteEdge(id).catch(() => undefined);
    throw err;
  }
}

/** Join two ports of one group: the dropped port's channel merges into the target's. */
export async function mergePortsConfirmed(
  merge: PortMerge,
  channels: Record<string, { name: string }>,
): Promise<boolean> {
  const keep = channels[merge.keep]?.name ?? merge.keep;
  const drop = channels[merge.drop]?.name ?? merge.drop;
  const ok = await confirmAction({
    title: `Merge channel ${drop} into ${keep}?`,
    body:
      `Everyone on ${drop} joins ${keep}: both become one channel with one port per group, and ` +
      `${drop}'s messages move to ${keep}. Agents that address ${drop} by name use ${keep} from now on.`,
    confirmLabel: 'Merge',
  });
  if (!ok) return false;
  await unwrap(
    api.POST('/api/channels/{channel_id}/merge', {
      params: { path: { channel_id: merge.keep } },
      body: { channel: merge.drop },
    }),
  );
  return true;
}

export function deleteEdge(id: string) {
  return unwrap(api.DELETE('/api/edges/{edge_id}', { params: { path: { edge_id: id } } }));
}

export function renameChannel(id: string, name: string) {
  return unwrap(
    api.PATCH('/api/channels/{channel_id}', {
      params: { path: { channel_id: id } },
      body: { name },
    }),
  );
}

/** A group's provider and model, or thinking level, for the inheriting agents inside; null clears. */
export function setGroupModel(id: string, body: Pick<NodePatch, 'agent_cli' | 'model' | 'thinking'>) {
  return unwrap(api.PATCH('/api/nodes/{node_id}', { params: { path: { node_id: id } }, body }));
}

export function renameNode(id: string, name: string) {
  return unwrap(
    api.PATCH('/api/nodes/{node_id}', {
      params: { path: { node_id: id } },
      body: { name },
    }),
  );
}

/** Delete a node after confirmation in the app dialog. Returns whether it was deleted. */
export async function deleteNodeConfirmed(node: GraphNode): Promise<boolean> {
  const ok = await confirmAction({
    title: node.kind === 'group' ? `Delete group "${node.name}"?` : `Delete agent "${node.name}"?`,
    body:
      node.kind === 'group'
        ? 'The group and every agent and group inside it are deleted, with their channels.'
        : 'The agent is stopped and removed with its channels, its container, workspace and transcript.',
    confirmLabel: 'Delete',
    danger: true,
  });
  if (!ok) return false;
  await unwrap(
    api.DELETE('/api/nodes/{node_id}', {
      params: { path: { node_id: node.id } },
    }),
  );
  const { selectedId, select } = useDashboard.getState();
  if (selectedId === node.id) select(null);
  return true;
}

/**
 * Delete several selected nodes after one confirmation that names what goes; a node inside another
 * selected group goes with that group. One node: the single delete. Returns whether it ran.
 */
export async function deleteNodesConfirmed(ids: string[]): Promise<boolean> {
  const nodes = useDashboard.getState().nodes as Record<string, GraphNode>;
  const roots = deletionRoots(ids, nodes);
  if (roots.length <= 1) return roots.length === 1 && deleteNodeConfirmed(nodes[roots[0]]);
  const ok = await confirmAction({ ...describeDeletion(roots, nodes), confirmLabel: 'Delete', danger: true });
  if (!ok) return false;
  for (const id of roots) {
    await unwrap(api.DELETE('/api/nodes/{node_id}', { params: { path: { node_id: id } } }));
  }
  const { selectedId, select } = useDashboard.getState();
  if (selectedId && roots.includes(selectedId)) select(null);
  return true;
}

/**
 * Carry out a palette drop: a preset id, or null for the blank agent. The blank agent, and a
 * preset with options to decide on (`asksAtCreation`), open the create dialog first.
 */
export async function applyPaletteDrop(presetId: string | null, action: PaletteDropAction): Promise<void> {
  const parent = action.parent;
  const preset = usePresets.getState().presets.find((p) => p.id === presetId);
  if (presetId === null || (preset && asksAtCreation(preset))) {
    // The create dialog fills in the rest. A drop on an agent stacks the new agent
    // once the dialog has created it (the dialog selects the new node, then closes).
    const store = useDashboard;
    const before = new Set(Object.keys(store.getState().nodes));
    const at = { parent, position: round(action.position) };
    if (preset) openCreateFromPreset(preset, at);
    else store.getState().openCreateAgent(at);
    if (action.type !== 'create-stack') return;
    const unsubscribe = store.subscribe((s) => {
      if (s.createAgent.open) return;
      unsubscribe();
      const created = s.selectedId;
      if (created && !before.has(created)) void stackNode(created, action.target).catch(console.error);
    });
    return;
  }
  const node = await instantiatePreset(presetId, {
    parent,
    position: round(action.position),
  });
  if (action.type === 'create-stack') await stackNode(node.id, action.target);
  useDashboard.getState().select(node.id);
}
