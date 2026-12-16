/**
 * Thinking level: one scale for every vendor (backend `domain/thinking.py`). An agent keeps its
 * level when the provider or model changes; the CLI is sent the model's own stage that fits it
 * (`modelcatalog/thinking.py`, mirrored here to show it).
 */
import type { GraphNode } from '../../api/types';
import { isGroup } from '../../api/types';
import { effortsFor, type Vendor } from './catalogue';

export const LEVELS = ['low', 'medium', 'high', 'xhigh', 'max'] as const;
export type Thinking = (typeof LEVELS)[number];
const ORDER = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'];
const ALIASES: Record<string, string> = { extra_high: 'xhigh', 'extra-high': 'xhigh', 'x-high': 'xhigh', maximum: 'max' };

export const LEVEL_LABELS: Record<Thinking, string> = {
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  xhigh: 'Extra high',
  max: 'Max',
};

export const isLevel = (value: string | null | undefined): value is Thinking =>
  !!value && (LEVELS as readonly string[]).includes(value);

/** The stage of `offered` (lowest first) that fits `level`; null when none is offered. */
export function pick(offered: string[], level: Thinking): string | null {
  const stages = offered.filter((s) => s !== 'default');
  if (!stages.length) return null;
  if (stages.includes(level)) return level;
  const rank = ORDER.indexOf(level);
  const known = stages
    .map((s) => [ORDER.indexOf(ALIASES[s] ?? s), s] as const)
    .filter(([r]) => r >= 0)
    .sort((a, b) => Math.abs(a[0] - rank) - Math.abs(b[0] - rank) || a[0] - b[0]);
  if (known.length) return known[0][1];
  const position = LEVELS.indexOf(level) / (LEVELS.length - 1);
  return stages[Math.round(position * (stages.length - 1))];
}

/**
 * What the CLI gets for `level` on this vendor's model: a stage, null (no stages: the CLI
 * decides), or undefined while the vendor is unknown (the level goes as it is).
 */
export function nativeFor(vendor: Vendor | undefined, model: string | null, level: Thinking | null): string | null | undefined {
  if (!level) return null;
  if (!vendor) return undefined;
  return pick(effortsFor(vendor, model).map((e) => e.id), level);
}

export interface Inherited {
  agent_cli: string;
  model: string | null;
  thinking: Thinking | null;
  /** Where each comes from, for the "Inherited" option: a group's name, the project or the dashboard. */
  modelFrom: string;
  thinkingFrom: string;
}

/**
 * What an agent in `parent` inherits: the nearest enclosing group that sets it, else the
 * project's effective setting (`settings.inherit.inherited` of the backend).
 */
export function inheritedFor(
  nodes: Record<string, GraphNode>,
  parent: string | null | undefined,
  project: { agent_cli: string; model: string | null; thinking: Thinking | null },
  projectLabel = 'project',
): Inherited {
  let model: Pick<Inherited, 'agent_cli' | 'model' | 'modelFrom'> | null = null;
  let thinking: Pick<Inherited, 'thinking' | 'thinkingFrom'> | null = null;
  for (let id = parent ?? null; id && !(model && thinking); ) {
    const node = nodes[id];
    if (!node || !isGroup(node)) break;
    if (!model && node.agent_cli) model = { agent_cli: node.agent_cli, model: node.model ?? null, modelFrom: `group ${node.name}` };
    if (!thinking && node.thinking) thinking = { thinking: node.thinking, thinkingFrom: `group ${node.name}` };
    id = node.parent ?? null;
  }
  return {
    ...(model ?? { agent_cli: project.agent_cli, model: project.model, modelFrom: projectLabel }),
    ...(thinking ?? { thinking: project.thinking, thinkingFrom: projectLabel }),
  };
}
