/** Pure helpers for the agent settings form: the editable draft and the PATCH it produces. */
import type { AgentNode, GraphNode, NodePatch } from '../../api/types';

export interface Capability {
  id: string;
  label: string;
  /** The capability it works only with (REQUIRES of the backend): it comes and goes with it. */
  requires?: string;
}

export const CAPABILITIES: Capability[] = [
  { id: 'network.read', label: 'Read the network' },
  { id: 'tasks.spawn', label: 'Spawn and delegate to agents' },
  { id: 'channels.manage', label: 'Add and delete edges' },
  { id: 'agents.configure', label: "Configure other agents" },
  { id: 'agents.delete', label: 'Delete agents and groups' },
  { id: 'skills.read', label: 'Read skills' },
  { id: 'skills.write', label: 'Write skills' },
  { id: 'transcripts.read', label: "Read others' transcripts" },
  {
    id: 'tasks.observe',
    label: 'Note task items and their progress on the Tasks board for the agents in its scope',
    requires: 'transcripts.read',
  },
  { id: 'attention.manage', label: 'Manage attention items' },
  // Only you grant it: no agent hands it out (USER_GRANTED of the backend).
  { id: 'bridges.spawn', label: 'Ask you to open, add and remove compute bridges; you approve each request' },
];

/**
 * The capability list after ticking or unticking one: a capability that requires another brings
 * it along, and unticking the base drops what requires it (it would do nothing on its own).
 */
export function toggleCapability(held: string[], id: string, on: boolean): string[] {
  if (on) {
    const base = CAPABILITIES.find((c) => c.id === id)?.requires;
    return [...new Set([...held, ...(base ? [base] : []), id])];
  }
  const dependents = new Set(CAPABILITIES.filter((c) => c.requires === id).map((c) => c.id));
  return held.filter((c) => c !== id && !dependents.has(c));
}

export interface AgentDraft {
  name: string;
  role_instructions: string;
  runtime: string;
  runtime_options: Record<string, unknown>;
  agent_cli: string;
  /** Empty: the CLI default (PLAN.md 11.11). */
  model: string;
  effort: string;
  unrestricted: boolean;
  wake_interval_s: number;
  wake_prompt: string;
  autocompact_enabled: boolean;
  /** Percent, 1..100 (stored as a fraction). */
  autocompact_percent: number;
  coordinator: boolean;
  manager: boolean;
  /** Level 0 only: may reach into other projects (PLAN.md 11.3). */
  cross_project: boolean;
  capabilities: string[];
}

/** Capabilities a manager holds by its role (PLAN.md 11.6). */
export const MANAGER_CAPABILITIES = ['network.read', 'tasks.spawn', 'agents.configure', 'agents.delete', 'channels.manage'];
/** Capabilities that change the network: a coordinator never uses them (skills.write it keeps). */
export const CHANGE_CAPABILITIES = ['tasks.spawn', 'agents.configure', 'agents.delete', 'channels.manage'];

export type Role = 'plain' | 'coordinator' | 'manager';

export function roleOf(draft: { coordinator: boolean; manager: boolean }): Role {
  return draft.manager ? 'manager' : draft.coordinator ? 'coordinator' : 'plain';
}

export function draftOf(node: AgentNode): AgentDraft {
  return {
    name: node.name,
    role_instructions: node.role_instructions,
    runtime: node.runtime,
    runtime_options: { ...(node.runtime_options as Record<string, unknown>) },
    agent_cli: node.agent_cli,
    model: node.model ?? '',
    effort: node.effort ?? '',
    unrestricted: node.unrestricted,
    wake_interval_s: node.options.wake_interval_s,
    wake_prompt: node.options.wake_prompt,
    autocompact_enabled: node.options.autocompact.enabled,
    autocompact_percent: Math.round(node.options.autocompact.threshold * 100),
    coordinator: node.options.coordinator ?? false,
    manager: node.options.manager ?? false,
    cross_project: node.options.cross_project ?? false,
    capabilities: [...node.capabilities].sort(),
  };
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** The fields that differ from the node, as a NodePatch; empty object when nothing changed. */
export function patchOf(node: AgentNode, draft: AgentDraft): NodePatch {
  const base = draftOf(node);
  const patch: NodePatch = {};
  if (draft.name.trim() !== base.name) patch.name = draft.name.trim();
  if (draft.role_instructions !== base.role_instructions) patch.role_instructions = draft.role_instructions;
  if (draft.runtime !== base.runtime) patch.runtime = draft.runtime;
  if (!same(draft.runtime_options, base.runtime_options) || patch.runtime) patch.runtime_options = draft.runtime_options;
  if (draft.agent_cli !== base.agent_cli) patch.agent_cli = draft.agent_cli;
  if (draft.model.trim() !== base.model) patch.model = draft.model.trim() || null;
  if (draft.effort !== base.effort) patch.effort = draft.effort || null;
  if (draft.unrestricted !== base.unrestricted) patch.unrestricted = draft.unrestricted;
  const options = {
    wake_interval_s: Math.max(0, Math.round(Number(draft.wake_interval_s) || 0)),
    wake_prompt: draft.wake_prompt,
    autocompact: {
      enabled: draft.autocompact_enabled,
      threshold: Math.min(1, Math.max(0.01, (Number(draft.autocompact_percent) || 80) / 100)),
    },
    coordinator: draft.coordinator,
    manager: draft.manager,
    cross_project: draft.cross_project,
  };
  const current = {
    wake_interval_s: node.options.wake_interval_s,
    wake_prompt: node.options.wake_prompt,
    autocompact: { enabled: node.options.autocompact.enabled, threshold: node.options.autocompact.threshold },
    coordinator: node.options.coordinator ?? false,
    manager: node.options.manager ?? false,
    cross_project: node.options.cross_project ?? false,
  };
  if (!same(options, current)) patch.options = options;
  const caps = [...draft.capabilities].sort();
  if (!same(caps, base.capabilities)) patch.capabilities = caps;
  return patch;
}

export function validate(draft: AgentDraft): string | null {
  if (!draft.name.trim()) return 'Name is required.';
  if (!Number.isFinite(Number(draft.wake_interval_s)) || Number(draft.wake_interval_s) < 0)
    return 'Wake interval must be 0 (off) or a positive number of seconds.';
  if (Number(draft.wake_interval_s) > 0 && !draft.wake_prompt.trim()) return 'A wake timer needs a wake prompt.';
  const pct = Number(draft.autocompact_percent);
  if (draft.autocompact_enabled && (!Number.isFinite(pct) || pct < 1 || pct > 100))
    return 'Compaction threshold must be between 1 and 100 %.';
  return null;
}

/**
 * Why the runtime select is locked, or null when it may change. Once the runtime created the
 * agent's task (``runtime_ref``), the backend refuses another runtime: the task would leak.
 */
export function runtimeLock(node: AgentNode, live: boolean): string | null {
  if (node.runtime_ref)
    return `This agent already has a ${node.runtime} task, so its runtime cannot change. Create a new agent for another runtime.`;
  if (live) return 'Stop the agent to change its runtime.';
  return null;
}

export interface ScopeInfo {
  /** 0 at the top level. */
  level: number;
  /** Name of the enclosing group, null at the top level. */
  groupName: string | null;
  agents: number;
  groups: number;
  /** Nodes beside this one (same parent). */
  beside: number;
  /** Nodes inside sibling groups, at any depth. */
  inside: number;
  /** Sibling groups. */
  siblingGroups: number;
}

/** The scope of a node (PLAN.md 11.6): its siblings and everything inside sibling groups. */
export function scopeOf(nodeId: string, nodes: Record<string, GraphNode>): ScopeInfo {
  const all = Object.values(nodes);
  const node = nodes[nodeId];
  const parent = node?.parent ?? null;
  const children = (p: string | null) => all.filter((n) => (n.parent ?? null) === p);
  let level = 0;
  for (let p = parent; p && nodes[p] && level < 1000; p = nodes[p].parent ?? null) level++;
  const info: ScopeInfo = {
    level,
    groupName: parent ? (nodes[parent]?.name ?? parent) : null,
    agents: 0,
    groups: 0,
    beside: 0,
    inside: 0,
    siblingGroups: 0,
  };
  const count = (n: GraphNode) => (n.kind === 'group' ? info.groups++ : info.agents++);
  const descend = (g: string) => {
    for (const c of children(g)) {
      count(c);
      info.inside++;
      if (c.kind === 'group') descend(c.id);
    }
  };
  for (const s of children(parent)) {
    if (s.id === nodeId) continue;
    count(s);
    info.beside++;
    if (s.kind === 'group') {
      info.siblingGroups++;
      descend(s.id);
    }
  }
  return info;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** "top level" or "level 2, inside group Build". */
export function levelText(scope: ScopeInfo): string {
  return scope.level === 0 ? 'top level' : `level ${scope.level}, inside group ${scope.groupName}`;
}

/** "Reaches 4 agents and 1 group: 3 beside it and 2 inside 1 sibling group." */
export function reachText(scope: ScopeInfo): string {
  if (scope.agents + scope.groups === 0) return 'Its scope is empty: nothing stands beside it.';
  const what = [scope.agents ? plural(scope.agents, 'agent') : '', scope.groups ? plural(scope.groups, 'group') : '']
    .filter(Boolean)
    .join(' and ');
  const where =
    scope.siblingGroups > 0
      ? `${scope.beside} beside it and ${scope.inside} inside ${plural(scope.siblingGroups, 'sibling group')}`
      : `all beside it`;
  return `Reaches ${what}: ${where}.`;
}

/** What the role lets this node do, in plain words. */
export function roleText(role: Role, scope: ScopeInfo): string {
  const where = levelText(scope);
  if (role === 'manager')
    return (
      `${scope.level === 0 ? 'Top-level manager, like the orchestrator' : `Manager at ${where}`}. ` +
      'It may message every node in its scope whether or not a channel is drawn, and create, edit, ' +
      'delete, start and stop agents and groups there and add or remove channels. It never changes ' +
      'itself or a manager at its own level, and makes managers only below its level.'
    );
  if (role === 'coordinator')
    return (
      `Coordinator at ${where}. It may message every node in its scope whether or not a channel is ` +
      'drawn, and changes nothing: no creating, editing or deleting.'
    );
  return `Plain agent at ${where}: it messages only over the channels drawn to it.`;
}
