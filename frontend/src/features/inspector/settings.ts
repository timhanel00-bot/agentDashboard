/** Pure helpers for the agent settings form: the editable draft and the PATCH it produces. */
import { isLevel, type Thinking } from '../models/thinking';
import type { AgentCreate, AgentNode, GraphNode, NodePatch, Schemas } from '../../api/types';

export interface Capability {
  id: string;
  label: string;
  /** The capability it widens; off by default and useless without it (OPTION_OF of the backend). */
  optionOf?: string;
  /**
   * The capability it works only with (REQUIRES of the backend). Unlike an option it is a plain
   * capability (a preset with it opens no dialog), but it comes and goes with its base.
   */
  requires?: string;
  /** Off by default and switched on by the user only; no agent hands it out (USER_GRANTED). */
  userGranted?: boolean;
  /** What it does while none of its options is on, said below it as the other choice. */
  without?: string;
  /** An option that has no effect while this other option is off. */
  onlyWith?: string;
}

/** In the order shown: groups as drop-downs (PLAN.md 6.1), what has no group below them. */
export const CAPABILITY_GROUPS: { label: string; capabilities: Capability[] }[] = [
  {
    label: 'Network',
    capabilities: [
      { id: 'network.read', label: 'Read the network' },
      { id: 'messages.scope', label: 'Message everyone in its scope, channel or not' },
      { id: 'channels.manage', label: 'Add and delete edges' },
      { id: 'transcripts.read', label: "Read others' transcripts" },
      {
        id: 'tasks.observe',
        label: 'Note task items and their progress on the Tasks board for the agents in its scope',
        requires: 'transcripts.read',
      },
    ],
  },
  {
    label: 'Agents',
    capabilities: [
      { id: 'tasks.spawn', label: 'Spawn and delegate to agents' },
      { id: 'agents.configure', label: 'Configure other agents' },
      {
        id: 'agents.tune',
        label:
          'Choose the model and thinking level of the agents in its scope, see their context use and compact them. A stronger model costs more. The provider stays yours',
        optionOf: 'agents.configure',
      },
      { id: 'agents.delete', label: 'Delete agents and groups' },
    ],
  },
  {
    label: 'Presets',
    capabilities: [
      {
        id: 'presets.configure',
        label:
          'Create, change and delete presets: name, instructions, skills, capabilities and options, never more than it could hand out itself. Presets that make managers, host files, runtime, CLI and model stay yours. Existing agents keep their settings',
        userGranted: true,
      },
    ],
  },
  {
    label: 'Skills',
    capabilities: [
      { id: 'skills.read', label: 'Read skills' },
      { id: 'skills.write', label: 'Write skills' },
    ],
  },
  {
    label: 'Repositories',
    capabilities: [
      { id: 'repos.manage', label: 'Read the repos of its level: fetch, CI, pull requests; sort handed-in branches' },
      { id: 'repos.configure', label: 'Dashboard internal: add, edit and remove the entries of the Repos view (branches, where pull requests go, the account). Nothing changes on GitHub or GitLab', optionOf: 'repos.manage' },
      { id: 'repos.publish', label: 'Request pushes and branch deletions. You can approve repeat fast-forwards per route', optionOf: 'repos.manage' },
      { id: 'repos.create', label: 'Create repositories on GitHub or GitLab with your token. You approve each one', optionOf: 'repos.manage' },
      { id: 'repos.archive', label: 'Archive or unarchive repositories on the forge. You approve each one', optionOf: 'repos.manage' },
      { id: 'repos.delete', label: 'Delete repositories on the forge for good. You approve each one', optionOf: 'repos.manage' },
      { id: 'repos.pr', label: 'Open and edit pull or merge requests. You approve each one', optionOf: 'repos.manage' },
      { id: 'repos.close', label: 'Close pull or merge requests without merging. You approve each one', optionOf: 'repos.manage' },
      { id: 'repos.comment', label: 'Comment on pull or merge requests. You approve each comment', optionOf: 'repos.manage' },
      { id: 'repos.approve', label: 'Give a pull or merge request an approving review, under your login. You confirm each one', optionOf: 'repos.manage' },
      { id: 'repos.automerge', label: 'Switch on auto-merge for a pull or merge request. You confirm each one', optionOf: 'repos.manage' },
      { id: 'repos.merge', label: 'Merge pull or merge requests. You confirm each one', optionOf: 'repos.manage' },
    ],
  },
  {
    label: 'Compute',
    capabilities: [
      {
        id: 'bridges.spawn',
        label: 'Open, add and remove compute bridges for agents in its scope',
        userGranted: true,
        without: 'No tick below: asks you for every request',
      },
      {
        id: 'bridges.manage',
        label:
          'Open and close offered bridges without asking each time, after one approval per machine. New and removed environments still ask every time',
        optionOf: 'bridges.spawn',
        userGranted: true,
      },
      {
        id: 'bridges.inspect',
        label:
          'Own access to every environment offered in its scope, on machines it has approval for. Works only together with bridges.manage',
        optionOf: 'bridges.spawn',
        userGranted: true,
        onlyWith: 'bridges.manage',
      },
      {
        id: 'folders.request',
        label: 'Ask for folders of a Slurm cluster for its jobs. Each request comes to you in Attention',
      },
      {
        id: 'folders.approve',
        label:
          'Approve, deny and revoke the folders other agents in its scope ask for, without you. Its own requests still go to you or another such agent',
        optionOf: 'folders.request',
        userGranted: true,
      },
    ],
  },
];

const UNGROUPED: Capability[] = [{ id: 'attention.manage', label: 'Manage attention items' }];

export const CAPABILITIES: Capability[] = [...CAPABILITY_GROUPS.flatMap((g) => g.capabilities), ...UNGROUPED];

export const optionsOf = (id: string): Capability[] => CAPABILITIES.filter((c) => c.optionOf === id);

/** What goes with a capability when it is switched off: its options and what requires it. */
export const dependentsOf = (id: string): Capability[] =>
  CAPABILITIES.filter((c) => c.optionOf === id || c.requires === id);

/** Whether the user decides on `id` when an agent gets it: it has options, or only the user grants it. */
export const decidedByUser = (id: string): boolean =>
  optionsOf(id).length > 0 || CAPABILITIES.some((c) => c.id === id && c.userGranted);

export interface AgentDraft {
  name: string;
  role_instructions: string;
  runtime: string;
  runtime_options: Record<string, unknown>;
  agent_cli: string;
  /** Empty: the CLI default (PLAN.md 11.11). */
  model: string;
  /** Follows groups, project and dashboard (then `agent_cli` and `model` show what it gets). */
  model_inherited: boolean;
  /** Null: the CLI default. */
  thinking: Thinking | null;
  /** An own stage outside the scale (Codex `ultra`); else derived and not edited. */
  effort: string;
  thinking_inherited: boolean;
  unrestricted: boolean;
  wake_interval_s: number;
  wake_prompt: string;
  /** Skip the wakes while no bridge is open or asked for; only with `bridges.spawn`. */
  wake_for_bridges: boolean;
  autocompact_enabled: boolean;
  /** Percent, 1..100 (stored as a fraction). */
  autocompact_percent: number;
  coordinator: boolean;
  manager: boolean;
  /** Level 0 only: may reach into other projects (PLAN.md 11.3). */
  cross_project: boolean;
  rank: Rank;
  /** Presets it may create with tasks.spawn; null: any. */
  spawns: string[] | null;
  /** Every start begins in the CLI's plan mode; from the preset or set here, never inherited. */
  plan_mode: boolean;
  capabilities: string[];
  /** Own skills; edited in the Skills tab, filled here only by `fillFromPreset`. */
  skills: string[];
  /** The look on the canvas (icon, colour, label); null: none. */
  preset: string | null;
}

export type Rank = AgentNode['options']['rank'];
export const RANKS: { value: string; label: string }[] = [
  { value: '', label: 'Automatic (role, capabilities, name)' },
  { value: 'worker', label: 'Worker' },
  { value: 'mid', label: 'Mid-level' },
  { value: 'top', label: 'Top-level' },
];

/** Capabilities held by a role (PLAN.md 11.6). */
export const COORDINATOR_CAPABILITIES = ['messages.scope'];
export const MANAGER_CAPABILITIES = [...COORDINATOR_CAPABILITIES, 'network.read', 'tasks.spawn', 'agents.configure', 'agents.delete', 'channels.manage'];
/** Capabilities that change the network: a coordinator never uses them (skills.write it keeps). */
export const CHANGE_CAPABILITIES = ['tasks.spawn', 'agents.configure', 'agents.tune', 'agents.delete', 'channels.manage'];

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
    model_inherited: !!node.model_inherited,
    thinking: node.thinking ?? null,
    effort: node.effort ?? '',
    thinking_inherited: !!node.thinking_inherited,
    unrestricted: node.unrestricted,
    wake_interval_s: node.options.wake_interval_s,
    wake_prompt: node.options.wake_prompt,
    wake_for_bridges: node.options.wake_for_bridges,
    autocompact_enabled: node.options.autocompact.enabled,
    autocompact_percent: Math.round(node.options.autocompact.threshold * 100),
    coordinator: node.options.coordinator ?? false,
    manager: node.options.manager ?? false,
    cross_project: node.options.cross_project ?? false,
    rank: node.options.rank ?? null,
    spawns: node.options.spawns ?? null,
    plan_mode: node.options.plan_mode ?? false,
    capabilities: [...node.capabilities].sort(),
    skills: [...node.skills],
    preset: node.preset ?? null,
  };
}

/** Skills every agent has anyway (BASE_SKILLS of the backend): never in an agent's own list. */
export const BASE_SKILLS = ['network-messaging'];

/** The create request of a new agent with the preset's values; its bundles follow by themselves. */
export function draftFromPreset(preset: Schemas['Preset']): Partial<AgentCreate> {
  return {
    preset: preset.id,
    role_instructions: preset.instructions.trim(),
    capabilities: [...preset.capabilities].sort(),
    skills: preset.skills.filter((s) => !BASE_SKILLS.includes(s)),
    options: {
      wake_interval_s: preset.wake_interval_s,
      wake_prompt: preset.wake_prompt,
      wake_for_bridges: preset.wake_for_bridges,
      autocompact: { enabled: false, threshold: 0.8 },
      coordinator: preset.coordinator,
      manager: preset.manager,
      cross_project: false,
      rank: preset.rank ?? null,
      spawns: preset.spawns ?? null,
      plan_mode: preset.plan_mode ?? false,
    },
    ...(!preset.default_cli && { agent_cli: preset.agent_cli, model: preset.model, model_inherited: false }),
    ...(!preset.default_thinking && { thinking: preset.thinking ?? null, thinking_inherited: false }),
    ...(preset.runtime && { runtime: preset.runtime, runtime_options: preset.runtime_options }),
  };
}

/**
 * Turn the draft into what the preset describes: role description, skills, capabilities and
 * options. Tasks differ in nothing else, so any task can become any other; its name, model,
 * runtime and session stay.
 */
export function fillFromPreset(draft: AgentDraft, preset: Schemas['Preset']): AgentDraft {
  return {
    ...draft,
    preset: preset.id,
    role_instructions: preset.instructions.trim(),
    wake_interval_s: preset.wake_interval_s,
    wake_prompt: preset.wake_prompt,
    wake_for_bridges: preset.wake_for_bridges,
    coordinator: preset.coordinator,
    manager: preset.manager,
    rank: preset.rank ?? null,
    spawns: preset.spawns ?? null,
    plan_mode: preset.plan_mode ?? false,
    capabilities: [...preset.capabilities].sort(),
    skills: preset.skills.filter((s) => !BASE_SKILLS.includes(s)),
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
  if (draft.model_inherited !== base.model_inherited) patch.model_inherited = draft.model_inherited;
  if (!draft.model_inherited) {
    if (draft.agent_cli !== base.agent_cli || patch.model_inherited === false) patch.agent_cli = draft.agent_cli;
    if (draft.model.trim() !== base.model || patch.model_inherited === false) patch.model = draft.model.trim() || null;
  }
  if (draft.thinking_inherited !== base.thinking_inherited) patch.thinking_inherited = draft.thinking_inherited;
  if (!draft.thinking_inherited) {
    const own = !draft.thinking && draft.effort && !isLevel(draft.effort);
    if (own && (draft.effort !== base.effort || patch.thinking_inherited === false)) patch.effort = draft.effort;
    else if (!own && (draft.thinking !== base.thinking || patch.thinking_inherited === false)) patch.thinking = draft.thinking;
  }
  if (draft.unrestricted !== base.unrestricted) patch.unrestricted = draft.unrestricted;
  const options = {
    wake_interval_s: Math.max(0, Math.round(Number(draft.wake_interval_s) || 0)),
    wake_prompt: draft.wake_prompt,
    wake_for_bridges: draft.wake_for_bridges,
    autocompact: {
      enabled: draft.autocompact_enabled,
      threshold: Math.min(1, Math.max(0.01, (Number(draft.autocompact_percent) || 80) / 100)),
    },
    coordinator: draft.coordinator,
    manager: draft.manager,
    cross_project: draft.cross_project,
    rank: draft.rank,
    spawns: draft.spawns,
    plan_mode: draft.plan_mode,
  };
  const current = {
    wake_interval_s: node.options.wake_interval_s,
    wake_prompt: node.options.wake_prompt,
    wake_for_bridges: node.options.wake_for_bridges,
    autocompact: { enabled: node.options.autocompact.enabled, threshold: node.options.autocompact.threshold },
    coordinator: node.options.coordinator ?? false,
    manager: node.options.manager ?? false,
    cross_project: node.options.cross_project ?? false,
    rank: node.options.rank ?? null,
    spawns: node.options.spawns ?? null,
    plan_mode: node.options.plan_mode ?? false,
  };
  if (!same(options, current)) patch.options = options;
  const caps = [...draft.capabilities].sort();
  if (!same(caps, base.capabilities)) patch.capabilities = caps;
  if (!same(draft.skills, base.skills)) patch.skills = draft.skills;
  if (draft.preset !== base.preset) patch.preset = draft.preset;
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
export function roleText(role: Role, scope: ScopeInfo, reaches = false): string {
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
  if (reaches) return `Plain agent at ${where}, but it may message every node in its scope (messages.scope).`;
  return `Plain agent at ${where}: it messages only over the channels drawn to it.`;
}
