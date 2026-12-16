import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AgentNode, GraphNode } from '../../api/types';
import { useDashboard } from '../../app/store';
import { AgentSettings } from './AgentSettings';

const agent = (id: string, parent: string | null, options: Partial<AgentNode['options']> = {}) =>
  ({
    id,
    kind: 'agent',
    name: id,
    parent,
    position: { x: 0, y: 0 },
    preset: null,
    project: 'p1',
    preset_applied: true,
    role_instructions: '',
    runtime: 'fake',
    runtime_options: {},
    runtime_ref: null,
    agent_cli: 'claude',
    model: null,
    thinking: null,
    effort: null,
    model_inherited: false,
    thinking_inherited: false,
    unrestricted: false,
    options: {
      wake_interval_s: 0,
      wake_prompt: '',
      autocompact: { enabled: false, threshold: 0.8 },
      coordinator: false,
      manager: false,
      cross_project: false, rank: null, spawns: null,
      ...options,
    },
    capabilities: [],
    skills: [],
    bridge_targets: [],
    state: 'created',
    session_id: null,
    session_cli: null,
    error: null,
  }) as AgentNode;

const group = { id: 'g1', kind: 'group', name: 'Build', project: 'p1', parent: null, position: { x: 0, y: 0 }, skills: [], agent_cli: null, model: null, thinking: null } as GraphNode;

function setup(node: AgentNode, others: GraphNode[]) {
  const nodes = Object.fromEntries([node, ...others].map((n) => [n.id, n]));
  useDashboard.setState({ nodes, runtimes: [] });
  render(<AgentSettings node={node} />);
}

describe('agent settings roles', () => {
  afterEach(() => useDashboard.setState({ nodes: {} }));

  it('describes a manager inside a group with its level and reach', () => {
    const me = agent('lead', 'g1', { manager: true });
    setup(me, [group, agent('w1', 'g1'), agent('w2', 'g1'), agent('top', null)]);
    const text = screen.getByTestId('role-text').textContent ?? '';
    expect(text).toMatch(/^Manager at level 1, inside group Build\./);
    expect(text).toContain('Reaches 2 agents: all beside it.');
    const coordinator = screen.getByRole('checkbox', { name: /Coordinator/ }) as HTMLInputElement;
    expect(coordinator.checked && coordinator.disabled).toBe(true);
    const spawn = screen.getByRole('checkbox', { name: /tasks\.spawn.*from the manager role/ }) as HTMLInputElement;
    expect(spawn.checked && spawn.disabled).toBe(true);
    const read = screen.getByRole('checkbox', { name: /skills\.read/ }) as HTMLInputElement;
    expect(read.checked || read.disabled).toBe(false);
    expect(screen.getByText(/Only you can make a top-level manager/)).toBeTruthy();
  });

  it('lets the user make a top-level agent a manager and says what it becomes', () => {
    const me = agent('boss', null);
    setup(me, [group, agent('w1', 'g1')]);
    expect(screen.getByTestId('role-text').textContent).toMatch(/^Plain agent at top level/);
    fireEvent.click(screen.getByRole('checkbox', { name: /Manager/ }));
    expect(screen.getByTestId('role-text').textContent).toMatch(/^Top-level manager, like the orchestrator\./);
    expect(screen.getByRole('button', { name: 'Save' })).not.toHaveProperty('disabled', true);
  });

  it('ticks what the manager role grants as soon as it is switched on, without storing it', () => {
    setup(agent('a', 'g1'), [group]);
    const channels = () => screen.getByRole('checkbox', { name: /channels\.manage/ }) as HTMLInputElement;
    expect(channels().checked).toBe(false);
    fireEvent.click(screen.getByRole('checkbox', { name: /Manager/ }));
    expect(channels().checked && channels().disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /Manager/ }));
    expect(channels().checked || channels().disabled).toBe(false);
  });

  it('marks change capabilities inactive for a coordinator', () => {
    setup(agent('c', null, { coordinator: true }), []);
    const spawn = screen.getByRole('checkbox', { name: /tasks\.spawn.*never used by a coordinator/ }) as HTMLInputElement;
    expect(spawn.checked).toBe(false);
    expect(spawn.disabled).toBe(true);
    expect(screen.getByTestId('role-text').textContent).toContain('Its scope is empty');
  });
});
