/**
 * Several selected nodes on the canvas (PLAN 11.12): what is selected, and what deleting it takes.
 * Pure functions; the canvas keeps the ids picked by a box or Shift+click in `useCanvas`.
 */
import type { GraphNode } from '../../api/types';

/** The selected nodes: the picked ones, then the inspector's node, each once and only if it exists. */
export function selectionIds(
  picked: readonly string[],
  selectedId: string | null,
  nodes: Record<string, GraphNode>,
): string[] {
  const ids = selectedId === null ? picked : [...picked, selectedId];
  return [...new Set(ids)].filter((id) => nodes[id]);
}

function ancestors(id: string, nodes: Record<string, GraphNode>): string[] {
  const out: string[] = [];
  for (let p = nodes[id]?.parent ?? null; p !== null && nodes[p]; p = nodes[p].parent ?? null) out.push(p);
  return out;
}

/** The nodes a deletion of `ids` removes one by one: a node inside another selected group goes with it. */
export function deletionRoots(ids: readonly string[], nodes: Record<string, GraphNode>): string[] {
  const chosen = new Set(ids.filter((id) => nodes[id]));
  return [...chosen].filter((id) => !ancestors(id, nodes).some((a) => chosen.has(a)));
}

/** What a group holds at any depth. */
export function contentsOf(group: string, nodes: Record<string, GraphNode>): { agents: number; groups: number } {
  let agents = 0;
  let groups = 0;
  for (const n of Object.values(nodes)) {
    if (n.id === group || !ancestors(n.id, nodes).includes(group)) continue;
    if (n.kind === 'group') groups += 1;
    else agents += 1;
  }
  return { agents, groups };
}

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

function list(names: string[]): string {
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : (names[0] ?? '');
}

/** The one confirmation for deleting several nodes: what goes, groups with what is inside them. */
export function describeDeletion(
  roots: readonly string[],
  nodes: Record<string, GraphNode>,
): { title: string; body: string } {
  const agents = roots.filter((id) => nodes[id]?.kind === 'agent');
  const groups = roots.filter((id) => nodes[id]?.kind === 'group');
  const what = [agents.length && count(agents.length, 'agent'), groups.length && count(groups.length, 'group')]
    .filter(Boolean)
    .join(' and ');
  const lines: string[] = [];
  if (agents.length) lines.push(`${agents.length === 1 ? 'Agent' : 'Agents'} ${list(agents.map((id) => nodes[id].name))}.`);
  for (const id of groups) {
    const inside = contentsOf(id, nodes);
    const parts = [inside.agents && count(inside.agents, 'agent'), inside.groups && count(inside.groups, 'group')].filter(Boolean);
    lines.push(`Group ${nodes[id].name}${parts.length ? ` with the ${parts.join(' and ')} inside it` : ''}.`);
  }
  lines.push('Agents are stopped and removed with their containers, workspaces and transcripts; channels go with them.');
  return { title: `Delete ${what}?`, body: lines.join(' ') };
}
