import { describe, expect, it } from 'vitest';
import type { GraphNode } from '../../api/types';
import { contentsOf, deletionRoots, describeDeletion, selectionIds } from './selection';

const node = (id: string, kind: 'agent' | 'group', parent: string | null = null): GraphNode =>
  ({ id, kind, name: id[0].toUpperCase() + id.slice(1), parent, position: { x: 0, y: 0 } }) as unknown as GraphNode;

// alpha and beta at the top; team holds carl and the nested group inner (with dora).
const nodes = Object.fromEntries(
  [
    node('alpha', 'agent'),
    node('beta', 'agent'),
    node('team', 'group'),
    node('carl', 'agent', 'team'),
    node('inner', 'group', 'team'),
    node('dora', 'agent', 'inner'),
  ].map((n) => [n.id, n]),
);

describe('selection', () => {
  it('is the picked nodes and the inspector node, each once, if they exist', () => {
    expect(selectionIds(['alpha', 'beta'], 'alpha', nodes)).toEqual(['alpha', 'beta']);
    expect(selectionIds(['alpha', 'gone'], 'carl', nodes)).toEqual(['alpha', 'carl']);
    expect(selectionIds([], null, nodes)).toEqual([]);
  });

  it('deletes a node inside another selected group with that group, not twice', () => {
    expect(deletionRoots(['team', 'carl', 'dora', 'alpha'], nodes)).toEqual(['team', 'alpha']);
    expect(deletionRoots(['inner', 'carl', 'dora'], nodes)).toEqual(['inner', 'carl']);
    expect(deletionRoots(['gone', 'beta'], nodes)).toEqual(['beta']);
  });

  it('counts what a group holds at any depth', () => {
    expect(contentsOf('team', nodes)).toEqual({ agents: 2, groups: 1 });
    expect(contentsOf('inner', nodes)).toEqual({ agents: 1, groups: 0 });
  });

  it('names what goes in one confirmation', () => {
    const { title, body } = describeDeletion(['alpha', 'beta', 'team'], nodes);
    expect(title).toBe('Delete 2 agents and 1 group?');
    expect(body).toContain('Agents Alpha and Beta.');
    expect(body).toContain('Group Team with the 2 agents and 1 group inside it.');
    expect(describeDeletion(['inner', 'carl'], nodes).title).toBe('Delete 1 agent and 1 group?');
  });
});
