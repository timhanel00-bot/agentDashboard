import { expect, it } from 'vitest';
import type { GraphNode } from '../../api/types';
import { actionsFor } from '../../app/registry';
import './index';

const labels = (node: object) =>
  actionsFor(node as GraphNode)
    .filter((a) => a.id.startsWith('open-'))
    .map((a) => a.label);

it('offers a terminal inside the container and one on this computer', () => {
  const agent = { kind: 'agent', runtime: 'terok', runtime_ref: 'p/t' };
  expect(labels(agent)).toEqual(['Open in Terminal (inside container)', 'Open in Terminal (local)']);
  expect(labels({ ...agent, runtime: 'fake' })).toEqual(['Open in Terminal (local)']);
  expect(labels({ ...agent, runtime_ref: null })).toEqual([]);
});
