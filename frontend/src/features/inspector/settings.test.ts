import { describe, expect, it } from 'vitest';
import type { AgentNode, GraphNode } from '../../api/types';
import { draftOf, fillFromPreset, patchOf, reachText, roleOf, roleText, runtimeLock, scopeOf, validate } from './settings';

const node = {
  id: 'a1',
  kind: 'agent',
  name: 'worker',
  parent: null,
  position: { x: 0, y: 0 },
  preset: null,
  project: 'p1',
  preset_applied: true,
  role_instructions: 'do work',
  runtime: 'fake',
  runtime_options: { project: 'p' },
  runtime_ref: null,
  agent_cli: 'claude',
  model: null,
  thinking: null,
  effort: null,
  model_inherited: false,
  thinking_inherited: false,
  unrestricted: false,
  options: { wake_interval_s: 0, wake_prompt: '', wake_for_bridges: false, autocompact: { enabled: false, threshold: 0.8 }, coordinator: false, manager: false, cross_project: false, rank: null, spawns: null, plan_mode: false },
  capabilities: ['skills.read', 'network.read'],
  skills: [],
  bridge_targets: [],
  state: 'idle',
  session_id: null,
  session_cli: null,
  error: null,
} as AgentNode;

describe('agent settings', () => {
  it('produces no patch for an unchanged draft', () => {
    expect(patchOf(node, draftOf(node))).toEqual({});
  });

  it('patches only what changed, with options as a whole', () => {
    const d = { ...draftOf(node), name: ' coder ', model: 'opus', wake_interval_s: 60, wake_prompt: 'check', wake_for_bridges: false, coordinator: true };
    expect(patchOf(node, d)).toEqual({
      name: 'coder',
      model: 'opus',
      options: { wake_interval_s: 60, wake_prompt: 'check', wake_for_bridges: false, autocompact: { enabled: false, threshold: 0.8 }, coordinator: true, manager: false, cross_project: false, rank: null, spawns: null, plan_mode: false },
    });
  });

  it('converts the compaction percentage and sorts capabilities', () => {
    const d = { ...draftOf(node), autocompact_enabled: true, autocompact_percent: 65, capabilities: ['tasks.spawn', 'network.read', 'skills.read'] };
    const patch = patchOf(node, d);
    expect(patch.options?.autocompact).toEqual({ enabled: true, threshold: 0.65 });
    expect(patch.capabilities).toEqual(['network.read', 'skills.read', 'tasks.spawn']);
  });

  it('sends runtime options with a runtime change and clears the model to null', () => {
    const withModel = { ...node, model: 'x' } as AgentNode;
    const d = { ...draftOf(withModel), runtime: 'terok', runtime_options: {}, model: '' };
    expect(patchOf(withModel, d)).toEqual({ runtime: 'terok', runtime_options: {}, model: null });
  });

  it('turns any task into what a preset describes', () => {
    const preset = {
      id: 'ci-fix', name: 'CI fix', instructions: ' Fix CI. ', capabilities: ['tasks.spawn', 'repos.manage'],
      skills: ['network-messaging', 'repo-control'], wake_interval_s: 0, wake_prompt: '', wake_for_bridges: false, coordinator: false,
      manager: false, rank: 'worker', spawns: ['worker'],
    } as unknown as Parameters<typeof fillFromPreset>[1];
    const lead = { ...node, preset: 'manager', options: { ...node.options, manager: true } } as AgentNode;
    const patch = patchOf(lead, fillFromPreset(draftOf(lead), preset));
    expect(patch).toEqual({
      preset: 'ci-fix',
      role_instructions: 'Fix CI.',
      capabilities: ['repos.manage', 'tasks.spawn'],
      skills: ['repo-control'],
      options: { ...node.options, rank: 'worker', spawns: ['worker'] },
    });
  });

  it('sends plan mode with the options and takes it from a preset', () => {
    expect(patchOf(node, { ...draftOf(node), plan_mode: true })).toEqual({ options: { ...node.options, plan_mode: true } });
    const planner = { id: 'planner', instructions: '', capabilities: [], skills: [], plan_mode: true } as unknown as Parameters<typeof fillFromPreset>[1];
    expect(fillFromPreset(draftOf(node), planner).plan_mode).toBe(true);
  });

  it('validates', () => {
    expect(validate(draftOf(node))).toBeNull();
    expect(validate({ ...draftOf(node), name: ' ' })).toMatch(/Name/);
    expect(validate({ ...draftOf(node), wake_interval_s: 30 })).toMatch(/wake prompt/);
    expect(validate({ ...draftOf(node), autocompact_enabled: true, autocompact_percent: 0 })).toMatch(/threshold/);
  });

  it('locks the runtime once the task exists', () => {
    expect(runtimeLock(node, false)).toBeNull();
    expect(runtimeLock(node, true)).toMatch(/Stop the agent/);
    expect(runtimeLock({ ...node, runtime_ref: 'fake-a1' } as AgentNode, false)).toMatch(/already has a fake task/);
  });

  it('reads missing role fields as off and sends only the role fields', () => {
    const old = { ...node, options: { ...node.options, coordinator: undefined, manager: undefined } } as unknown as AgentNode;
    const d = draftOf(old);
    expect(d.coordinator).toBe(false);
    expect(patchOf(old, d)).toEqual({});
    const patch = patchOf(old, { ...d, manager: true });
    expect(patch.options).toMatchObject({ coordinator: false, manager: true });
    expect(patch.options).not.toHaveProperty('super_mode');
    expect(roleOf({ coordinator: true, manager: true })).toBe('manager');
  });
});

describe('scope', () => {
  const n = (id: string, kind: 'agent' | 'group', parent: string | null, name = id) =>
    ({ id, kind, name, parent }) as GraphNode;
  const nodes = Object.fromEntries(
    [
      n('orch', 'agent', null, 'orchestrator'),
      n('top', 'agent', null),
      n('G1', 'group', null, 'Build'),
      n('me', 'agent', 'G1'),
      n('sib', 'agent', 'G1'),
      n('G2', 'group', 'G1'),
      n('w1', 'agent', 'G2'),
      n('w2', 'agent', 'G2'),
      n('G3', 'group', 'G2'),
      n('w3', 'agent', 'G3'),
    ].map((x) => [x.id, x]),
  );

  it('counts siblings and everything inside sibling groups, never itself', () => {
    const s = scopeOf('me', nodes);
    expect(s).toMatchObject({ level: 1, groupName: 'Build', agents: 4, groups: 2, beside: 2, inside: 4, siblingGroups: 1 });
    expect(reachText(s)).toBe('Reaches 4 agents and 2 groups: 2 beside it and 4 inside 1 sibling group.');
    expect(roleText('coordinator', s)).toMatch(/^Coordinator at level 1, inside group Build\./);
  });

  it('names a top-level manager like the orchestrator and reaches the whole network', () => {
    const s = scopeOf('orch', nodes);
    expect(s.level).toBe(0);
    expect(s.agents + s.groups).toBe(9);
    expect(roleText('manager', s)).toMatch(/^Top-level manager, like the orchestrator\./);
    expect(roleText('manager', scopeOf('w1', nodes))).toMatch(/^Manager at level 2, inside group G2/);
  });

  it('says when the scope is empty', () => {
    expect(reachText(scopeOf('w3', nodes))).toMatch(/empty/);
    expect(reachText(scopeOf('sib', { sib: nodes.sib, x: n('x', 'agent', 'G1') }))).toBe('Reaches 1 agent: all beside it.');
  });
});
