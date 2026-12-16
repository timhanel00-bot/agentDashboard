/**
 * What the Compute view shows, derived from the topology (pure). The server sends only the stored
 * offer rules; what is effective where follows the registry's rule: the nearest scope with an
 * entry decides (the task, its groups from the inside out, its project, the dashboard).
 */
import type { Schemas } from '../../api/types';
import { groupByMachine, unitColours, type UnitGroup } from '../bridge/units';

export type Topology = Schemas['ComputeTopology'];
export type Unit = Schemas['Bridge'];
export type ScopeLine = Schemas['ScopeLine'];
export type OfferEntry = Schemas['OfferEntry'];
export type Gateway = Schemas['BridgeTargets'];

export interface Effective {
  offered: boolean;
  /** The scope whose entry decides; null when no scope on the way up has one. */
  origin: string | null;
}

export type RailKind = 'own' | 'inherited' | 'excluded';

export interface Rail {
  unit: string;
  kind: RailKind;
  /** Where the offer comes from (for `inherited`, and the scope above for `excluded`). */
  origin: string | null;
}

export type LiveKind = 'open' | 'connecting' | 'unavailable' | 'idle';

export interface LiveLine {
  unit: string;
  agent: string;
  kind: LiveKind;
  /** Access of an agent that manages the machine's bridges, to look after it. */
  mandate: boolean;
}

export interface TaskDot {
  unit: string;
  /** Open for the task (the user's click), not only offered. */
  open: boolean;
  /** Left out at this very task (an exclusion entry of its own). */
  excluded: boolean;
  /** There because the agent manages the machine's bridges, not (only) by an offer. */
  mandate: boolean;
}

export interface Model {
  topology: Topology;
  units: Record<string, Unit>;
  groups: UnitGroup<Unit>[];
  scopes: Record<string, ScopeLine>;
  children: Record<string, string[]>;
  /** unit -> scope -> offered */
  entries: Record<string, Record<string, boolean>>;
  colours: Record<string, number>;
}

export function model(topology: Topology): Model {
  const units = Object.fromEntries(topology.units.map((u) => [u.id, u]));
  const scopes = Object.fromEntries(topology.scopes.map((s) => [s.scope.scope, s]));
  const children: Record<string, string[]> = {};
  for (const line of topology.scopes) {
    if (line.parent) (children[line.parent] ??= []).push(line.scope.scope);
  }
  const entries: Record<string, Record<string, boolean>> = {};
  for (const e of topology.entries) (entries[e.unit] ??= {})[e.scope] = e.offered;
  return {
    topology,
    units,
    groups: groupByMachine(topology.units),
    scopes,
    children,
    entries,
    colours: unitColours(topology.units.map((u) => u.id)),
  };
}

/** `scope` and the scopes it inherits from, nearest first. */
export function chain(m: Model, scope: string): string[] {
  const out: string[] = [];
  for (let s: string | null | undefined = scope; s && !out.includes(s); s = m.scopes[s]?.parent) out.push(s);
  return out;
}

export function effective(m: Model, unit: string, scope: string): Effective {
  const own = m.entries[unit] ?? {};
  const origin = chain(m, scope).find((s) => s in own) ?? null;
  return { offered: origin !== null && own[origin], origin };
}

/** The tabs on a scope box's left edge: one per unit that is offered there or left out there. */
export function rails(m: Model, scope: string): Rail[] {
  const out: Rail[] = [];
  for (const unit of railUnits(m)) {
    const here = effective(m, unit, scope);
    if (here.origin === scope) {
      if (here.offered) out.push({ unit, kind: 'own', origin: scope });
      else {
        const parent = m.scopes[scope]?.parent;
        const above = parent ? effective(m, unit, parent) : { offered: false, origin: null };
        if (above.offered) out.push({ unit, kind: 'excluded', origin: above.origin });
      }
    } else if (here.offered) out.push({ unit, kind: 'inherited', origin: here.origin });
  }
  return out;
}

/** Units with any rule, in the order of their rail slot (machine by machine). */
export function railUnits(m: Model): string[] {
  return m.groups
    .flatMap((g) => [...(g.machine ? [g.machine] : []), ...g.environments])
    .map((u) => u.id)
    .filter((id) => m.entries[id]);
}

/** One line per task that has a unit switched on: how it looks depends on its state. */
export function liveLines(m: Model): LiveLine[] {
  const out: LiveLine[] = [];
  for (const unit of m.topology.units) {
    for (const task of unit.open) {
      let kind: LiveKind;
      if (!task.active) kind = 'idle';
      else if (task.state === 'Open') kind = 'open';
      else if (task.state === 'Unavailable' || unit.route === 'failed') kind = 'unavailable';
      else kind = 'connecting';
      out.push({ unit: unit.id, agent: task.agent, kind, mandate: task.by_mandate });
    }
  }
  return out;
}

/** The dots of a task pill: every unit offered to it, filled when it is open there. */
export function taskDots(m: Model, agent: string): TaskDot[] {
  const scope = `node:${agent}`;
  const out: TaskDot[] = [];
  const access = new Set(m.topology.mandates.filter((x) => x.agent === agent).flatMap((x) => x.access));
  for (const unit of m.topology.units) {
    const here = effective(m, unit.id, scope);
    const task = unit.open.find((t) => t.agent === agent);
    const open = !!task;
    const mandate = task ? task.by_mandate : !here.offered && access.has(unit.id);
    const excluded = here.origin === scope && !here.offered && !mandate;
    if (here.offered || open || excluded || mandate) out.push({ unit: unit.id, open, excluded, mandate });
  }
  return out;
}

export type DropEffect =
  | { kind: 'offer' }
  /** Already offered there, by this scope or one above: nothing to do. */
  | { kind: 'already'; from: string };

/** What dropping a cable of `unit` on `scope` would do. */
export function dropEffect(m: Model, unit: string, scope: string): DropEffect {
  const here = effective(m, unit, scope);
  return here.offered && here.origin ? { kind: 'already', from: here.origin } : { kind: 'offer' };
}

/** Whether `inner` is `outer` or lies inside it. */
export const within = (m: Model, inner: string, outer: string) => chain(m, inner).includes(outer);

/** Scope ids of the tasks (and what is inside the scope) for which `unit` is effectively offered. */
export function offeredScopes(m: Model, unit: string): Set<string> {
  return new Set(m.topology.scopes.map((s) => s.scope.scope).filter((s) => effective(m, unit, s).offered));
}

/** Everything a hover highlights: units, scopes and machines; null when nothing is hovered. */
export interface Focus {
  units: Set<string>;
  scopes: Set<string>;
  machines: Set<string>;
}

export type Hover = { kind: 'unit' | 'machine' | 'task'; id: string } | null;

export function focusOf(m: Model, hover: Hover): Focus | null {
  if (!hover) return null;
  const units = new Set<string>();
  const scopes = new Set<string>();
  if (hover.kind === 'task') {
    const scope = `node:${hover.id}`;
    for (const dot of taskDots(m, hover.id)) if (!dot.excluded) units.add(dot.unit);
    for (const s of chain(m, scope)) scopes.add(s);
  } else {
    const ids = hover.kind === 'unit' ? [hover.id] : m.topology.units.filter((u) => (u.parent ?? u.id) === hover.id).map((u) => u.id);
    for (const id of ids) {
      units.add(id);
      for (const s of offeredScopes(m, id)) scopes.add(s);
      for (const t of m.units[id]?.open ?? []) scopes.add(`node:${t.agent}`);
    }
  }
  const machines = new Set([...units].map((u) => m.units[u]?.parent ?? u));
  if (hover.kind === 'machine') machines.add(hover.id);
  return { units, scopes, machines };
}

/** "1 login · 3 containers" */
export function cordLabel(count: number): string {
  return `1 login · ${count} ${count === 1 ? 'container' : 'containers'}`;
}

/** Idle stop in words: "stops after 1 day unused". */
export function idleText(seconds: number): string {
  if (!seconds) return '';
  const units: [number, string][] = [
    [86400, 'day'],
    [3600, 'hour'],
    [60, 'minute'],
  ];
  const [size, word] = units.find(([s]) => seconds >= s && seconds % s === 0) ?? [1, 'second'];
  const n = seconds / size;
  return `stops after ${n} ${word}${n === 1 ? '' : 's'} unused`;
}

/** The same, short: "1 d", "8 h". */
export function idleShort(seconds: number): string {
  if (!seconds) return '';
  if (seconds % 86400 === 0) return `${seconds / 86400} d`;
  if (seconds % 3600 === 0) return `${seconds / 3600} h`;
  if (seconds % 60 === 0) return `${seconds / 60} min`;
  return `${seconds} s`;
}
