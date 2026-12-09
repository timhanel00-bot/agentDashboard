/** Elevated agents (PLAN 11.6): a manager, a coordinator, or neither. */
import type { GraphNode } from '../../api/types';

export type Elevation = 'manager' | 'coordinator' | null;

export function elevationOf(node: GraphNode | undefined): Elevation {
  if (!node || node.kind !== 'agent') return null;
  if (node.options.manager) return 'manager';
  if (node.options.coordinator) return 'coordinator';
  return null;
}
