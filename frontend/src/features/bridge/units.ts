/**
 * Units are machines (their default environment) and their environments (`<machine>.<env>`).
 * Shared by every place that lists them: one colour per unit and the grouping by machine.
 */

/** Colours of the unit palette (`--unit-1` … `--unit-8`, bridge.css). */
export const UNIT_COLOURS = 8;

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/**
 * A palette slot (1…8) for each unit, stable per id: every unit starts at the slot its id hashes
 * to and moves on to the next free one, in id order. A new unit moves another only when they
 * would share a colour.
 */
export function unitColours(ids: Iterable<string>): Record<string, number> {
  const sorted = [...new Set(ids)].sort();
  const taken = new Set<number>();
  const out: Record<string, number> = {};
  for (const id of sorted) {
    let slot = hash(id) % UNIT_COLOURS;
    if (taken.size < UNIT_COLOURS) {
      while (taken.has(slot)) slot = (slot + 1) % UNIT_COLOURS;
    }
    taken.add(slot);
    out[id] = slot + 1;
  }
  return out;
}

export const unitColour = (slot: number | undefined) => (slot ? `var(--unit-${slot})` : 'var(--color-text-faint)');

/** Short letters for a unit, for tooltips and dots: "HA" or "HA·RO". */
export function initials(name: string): string {
  const words = name.split(/[^A-Za-z0-9]+/).filter(Boolean);
  if (!words.length) return '?';
  return (words.length > 1 ? words[0][0] + words[1][0] : words[0].slice(0, 2)).toUpperCase();
}

interface Groupable {
  id: string;
  name: string;
  parent?: string | null;
}

export interface UnitGroup<T extends Groupable> {
  /** The machine's id. */
  id: string;
  /** The machine itself (its default environment), when it is in the list. */
  machine: T | null;
  /** The machine's environments, by name. */
  environments: T[];
}

/** Units grouped under their machine, machines by name; the order every list uses. */
export function groupByMachine<T extends Groupable>(units: T[]): UnitGroup<T>[] {
  const groups = new Map<string, UnitGroup<T>>();
  const group = (id: string) => {
    let g = groups.get(id);
    if (!g) groups.set(id, (g = { id, machine: null, environments: [] }));
    return g;
  };
  for (const unit of units) {
    if (unit.parent) group(unit.parent).environments.push(unit);
    else group(unit.id).machine = unit;
  }
  const label = (g: UnitGroup<T>) => (g.machine?.name ?? g.id).toLowerCase();
  const out = [...groups.values()].sort((a, b) => label(a).localeCompare(label(b)) || a.id.localeCompare(b.id));
  for (const g of out) g.environments.sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()));
  return out;
}

/** The units of the groups in list order: each machine, then its environments. */
export const flatten = <T extends Groupable>(groups: UnitGroup<T>[]): T[] =>
  groups.flatMap((g) => [...(g.machine ? [g.machine] : []), ...g.environments]);
