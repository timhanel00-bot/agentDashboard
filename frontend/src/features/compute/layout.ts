/**
 * The layout of the Map (pure): where the hub, every rack, module, port, scope box and task pill
 * sits, and the paths of cords, cables and live lines. Three columns, left to right: this
 * computer, the machines, who may use them. Every element has a stable id, so the view can
 * animate from one layout to the next.
 */
import { blockOf } from './status';
import { chain, cordLabel, liveLines, model, railUnits, rails, type LiveKind, type Model, type RailKind, type Topology } from './derive';

export interface Point {
  x: number;
  y: number;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export const SIZES = {
  pad: 28,
  top: 52,
  hubW: 220,
  hubH: 168,
  cordGap: 150,
  rackW: 316,
  rackHead: 48,
  rackPad: 10,
  moduleH: 66,
  /** One row of the job lane under a multi-job Slurm unit, and the lane's padding. */
  laneRow: 26,
  lanePad: 8,
  moduleGap: 6,
  slotH: 40,
  /** A slot that says why it takes no environment, with what helps. */
  blockH: 100,
  formH: 400,
  /** "+ machine" under the last rack, and alone in an empty column. */
  addH: 46,
  addFirstH: 132,
  rackGap: 28,
  cableGap: 220,
  scopeW: 440,
  headH: 34,
  taskH: 30,
  gap: 8,
  padB: 10,
  padR: 10,
  railPad: 12,
  railStep: 7,
  plugStep: 18,
};

/** Tiles in a lane: two in a row, at most two rows (the rest is "+n"). */
export const LANE_TILES = 4;

/** Rows of the job lane. A machine with job kinds: one row per kind of the unit (one that says
 * so where there is none). Else: the jobs, and the start tile when no shared job runs. */
export function laneRows(
  jobs: { unit: string; kind: string; state: string }[],
  unit: string,
  kinds?: { kinds: { units: string[] }[] } | null,
): number {
  if (kinds?.kinds.length) return Math.max(1, kinds.kinds.filter((k) => k.units.includes(unit)).length);
  const own = jobs.filter((j) => j.unit === unit);
  const start = own.some((j) => j.kind === 'shared' && j.state !== 'terminal') ? 0 : 1;
  return Math.min(LANE_TILES, own.length + start) > 2 ? 2 : 1;
}

export interface UiState {
  /** Explicit expand (false) or collapse (true) per scope; the rest follows `defaultCollapsed`. */
  collapsed: Record<string, boolean>;
  /** The project shown on the canvas: the other projects start collapsed. */
  currentProject: string | null;
  /** The machine whose "+ environment" slot is a form now. */
  form: string | null;
  /** The height that form asks for (0: `SIZES.formH`). */
  formH?: number;
  /** The width the stage may take (the view minus an open side sheet); 0: the natural width. */
  width?: number;
}

export interface ModuleLayout {
  id: string;
  rect: Rect;
  port: Point;
  /** The lane of its jobs, at the bottom of the module; null where there are none. */
  lane: Rect | null;
}

export interface RackLayout {
  id: string;
  rect: Rect;
  modules: ModuleLayout[];
  slot: Rect;
}

export interface RailTab {
  unit: string;
  kind: RailKind;
  x: number;
  /** Where the tab starts: for an offer of the box itself, the height of its plug. */
  y: number;
  origin: string | null;
}

export interface BoxLayout {
  id: string;
  kind: 'dashboard' | 'project' | 'group';
  rect: Rect;
  collapsed: boolean;
  rails: RailTab[];
  /** Groups and tasks inside (for the summary of a collapsed box). */
  groups: number;
  tasks: number;
}

export interface TaskLayout {
  id: string;
  scope: string;
  rect: Rect;
}

export interface CableLayout {
  id: string;
  unit: string;
  scope: string;
  d: string;
  from: Point;
  plug: Point;
}

export interface LineLayout {
  id: string;
  unit: string;
  /** The task, or the collapsed box that stands for its tasks. */
  target: string;
  kind: LiveKind;
  /** All of it is access of agents that manage the machine. */
  mandate: boolean;
  count: number;
  d: string;
}

/** A private job and the task it belongs to. */
export interface JobLineLayout {
  id: string;
  task: string;
  /** Pending and the like: drawn dashed. */
  waiting: boolean;
  d: string;
}

export interface CordLayout {
  id: string;
  d: string;
  mid: Point;
  label: string;
}

export interface Layout {
  width: number;
  height: number;
  /** Width of the rail area at the left edge of every box. */
  railW: number;
  columns: { hub: number; machines: number; scopes: number };
  hub: Rect;
  racks: RackLayout[];
  /** "+ machine": where the next machine will appear. */
  add: Rect;
  boxes: BoxLayout[];
  tasks: TaskLayout[];
  cables: CableLayout[];
  lines: LineLayout[];
  jobLines: JobLineLayout[];
  cords: CordLayout[];
}

const r1 = (n: number) => Math.round(n * 10) / 10;

/** The sizes for a stage of `width`: the gaps for cords and cables shrink first, then the
 * scope column, down to a minimum (the stage scrolls then). */
export function fit(width: number): typeof SIZES {
  const natural = SIZES.pad * 2 + SIZES.hubW + SIZES.cordGap + SIZES.rackW + SIZES.cableGap + SIZES.scopeW;
  let over = width ? natural - width : 0;
  if (over <= 0) return SIZES;
  const take = (value: number, least: number) => {
    const cut = Math.min(over, value - least);
    over -= cut;
    return value - cut;
  };
  const cableGap = take(SIZES.cableGap, 150);
  const cordGap = take(SIZES.cordGap, 100);
  const scopeW = take(SIZES.scopeW, 360);
  return { ...SIZES, cableGap, cordGap, scopeW };
}

/** A cable: a cubic curve that sags a little, like a real one. */
export function cablePath(a: Point, b: Point): string {
  const dx = b.x - a.x;
  const sag = Math.min(44, Math.abs(dx) * 0.1 + Math.abs(b.y - a.y) * 0.06);
  return `M ${r1(a.x)} ${r1(a.y)} C ${r1(a.x + dx * 0.45)} ${r1(a.y + sag)}, ${r1(b.x - dx * 0.45)} ${r1(b.y + sag)}, ${r1(b.x)} ${r1(b.y)}`;
}

/** A taut line with horizontal ends (cords and live lines). */
export function tautPath(a: Point, b: Point): string {
  const dx = Math.max(40, (b.x - a.x) * 0.5);
  return `M ${r1(a.x)} ${r1(a.y)} C ${r1(a.x + dx)} ${r1(a.y)}, ${r1(b.x - dx)} ${r1(b.y)}, ${r1(b.x)} ${r1(b.y)}`;
}

/** A point of the taut curve from `a` to `b` at `t` (0…1). */
function tautAt(a: Point, b: Point, t: number): Point {
  const dx = Math.max(40, (b.x - a.x) * 0.5);
  const c1 = { x: a.x + dx, y: a.y };
  const c2 = { x: b.x - dx, y: b.y };
  const u = 1 - t;
  const at = (p: number, q: number, r: number, s: number) => u * u * u * p + 3 * u * u * t * q + 3 * u * t * t * r + t * t * t * s;
  return { x: at(a.x, c1.x, c2.x, b.x), y: at(a.y, c1.y, c2.y, b.y) };
}

export const defaultCollapsed = (kind: string, scope: string, ui: UiState) =>
  ui.collapsed[scope] ?? (kind === 'project' && scope !== ui.currentProject);

export function layout(topology: Topology, ui: UiState, given?: Model): Layout {
  const m = given ?? model(topology);
  const S = fit(ui.width ?? 0);
  const hubX = S.pad;
  const machinesX = hubX + S.hubW + S.cordGap;
  const scopesX = machinesX + S.rackW + S.cableGap;

  // ---------------------------------------------------------------- machines
  const racks: RackLayout[] = [];
  const ports: Record<string, Point> = {};
  /** Where the lines of a unit's private jobs leave the rack. */
  const lanes: Record<string, Point> = {};
  let y = S.top;
  for (const group of m.groups) {
    const units = [...(group.machine ? [group.machine] : []), ...group.environments];
    const modules: ModuleLayout[] = [];
    let my = y + S.rackHead;
    for (const unit of units) {
      const laned = unit.jobs && unit.configured;
      const kinds = topology.job_kinds?.find((k) => k.machine === group.id);
      const laneH = laned ? laneRows(topology.jobs, unit.id, kinds) * S.laneRow + S.lanePad : 0;
      const rect = {
        x: machinesX + S.rackPad,
        y: my,
        w: S.rackW - 2 * S.rackPad,
        h: S.moduleH + laneH,
      };
      const port = { x: machinesX + S.rackW, y: my + S.moduleH / 2 };
      const lane = laned ? { x: rect.x, y: my + S.moduleH, w: rect.w, h: laneH } : null;
      modules.push({ id: unit.id, rect, port, lane });
      ports[unit.id] = port;
      if (lane) lanes[unit.id] = { x: machinesX + S.rackW, y: lane.y + laneH / 2 };
      my += rect.h + S.moduleGap;
    }
    const slot = {
      x: machinesX + S.rackPad,
      y: my,
      w: S.rackW - 2 * S.rackPad,
      h: ui.form === group.id ? ui.formH || S.formH : blockOf(topology.gateway, group.machine, group.id) ? S.blockH : S.slotH,
    };
    const h = my + slot.h + S.rackPad - y;
    racks.push({
      id: group.id,
      rect: { x: machinesX, y, w: S.rackW, h },
      modules,
      slot,
    });
    y += h + S.rackGap;
  }
  const add = { x: machinesX, y, w: S.rackW, h: racks.length ? S.addH : S.addFirstH };
  const machinesBottom = add.y + add.h;

  // ---------------------------------------------------------------- hub and cords
  const hub = { x: hubX, y: S.top, w: S.hubW, h: S.hubH };
  // No cord to a machine the gateway does not have: nothing connects it any more.
  const live = racks.filter((rack) => m.units[rack.id]?.configured);
  const cords: CordLayout[] = live.map((rack, i) => {
    const spread = Math.min(18, (S.hubH - 100) / Math.max(1, live.length));
    const a = { x: hub.x + hub.w, y: hub.y + 84 + i * spread };
    const b = { x: rack.rect.x, y: rack.rect.y + S.rackHead / 2 };
    return {
      id: rack.id,
      d: tautPath(a, b),
      mid: tautAt(a, b, 0.5),
      label: cordLabel(rack.modules.length),
    };
  });

  // ---------------------------------------------------------------- scopes
  const slots = railUnits(m);
  const railW = S.railPad + slots.length * S.railStep;
  const boxes: BoxLayout[] = [];
  const tasks: TaskLayout[] = [];
  const visible = new Set<string>();

  const count = (scope: string): { groups: number; tasks: number } => {
    let groups = 0;
    let taskCount = 0;
    for (const child of m.children[scope] ?? []) {
      const kind = m.scopes[child].scope.kind;
      if (kind === 'task') taskCount += 1;
      else {
        groups += kind === 'group' ? 1 : 0;
        const inner = count(child);
        groups += inner.groups;
        taskCount += inner.tasks;
      }
    }
    return { groups, tasks: taskCount };
  };

  const place = (scope: string, x: number, top: number, w: number): number => {
    const line = m.scopes[scope];
    visible.add(scope);
    if (line.scope.kind === 'task') {
      tasks.push({
        id: scope.slice('node:'.length),
        scope,
        rect: { x, y: top, w, h: S.taskH },
      });
      return S.taskH;
    }
    const kind = line.scope.kind;
    const collapsed = kind !== 'dashboard' && defaultCollapsed(kind, scope, ui);
    let cy = top + S.headH;
    if (!collapsed) {
      const kids = m.children[scope] ?? [];
      for (const child of kids) {
        cy += place(child, x + railW, cy, w - railW - S.padR) + S.gap;
      }
      if (kids.length) cy -= S.gap;
      cy += S.padB;
    }
    const h = Math.max(cy - top, S.headH + (collapsed ? 0 : 6));
    // The box's own offers plug into its left edge, one below the other; their rails start there.
    let own = 0;
    const tabs = rails(m, scope).map((rail) => ({
      ...rail,
      x: x + 8 + slots.indexOf(rail.unit) * S.railStep,
      y: rail.kind === 'own' ? top + S.headH / 2 + own++ * S.plugStep : rail.kind === 'excluded' ? top + S.headH - 2 : top + 9,
    }));
    boxes.push({
      id: scope,
      kind,
      rect: { x, y: top, w, h },
      collapsed,
      rails: tabs,
      ...count(scope),
    });
    return h;
  };
  const root = m.topology.scopes.find((s) => !s.parent);
  const scopesBottom = root ? S.top + place(root.scope.scope, scopesX, S.top, S.scopeW) : S.top;
  // Outer boxes first, so inner ones are drawn above them.
  boxes.sort((a, b) => chain(m, a.id).length - chain(m, b.id).length);

  const boxById = Object.fromEntries(boxes.map((b) => [b.id, b]));
  const taskById = Object.fromEntries(tasks.map((t) => [t.scope, t]));
  /** Where a scope lands: its plug on the box's rail, or the left end of a task pill. */
  const landing = (scope: string, unit: string): Point | null => {
    const task = taskById[scope];
    if (task) return { x: task.rect.x, y: task.rect.y + S.taskH / 2 };
    const box = boxById[scope];
    if (!box) return null;
    const own = box.rails.find((r) => r.unit === unit && r.kind === 'own');
    return { x: box.rect.x, y: own ? own.y : box.rect.y + S.headH / 2 };
  };
  /** The nearest scope that is drawn (a task inside a collapsed project is not). */
  const anchor = (scope: string) => chain(m, scope).find((s) => visible.has(s)) ?? null;

  // ---------------------------------------------------------------- cables: the stored offers
  const cables: CableLayout[] = [];
  for (const entry of m.topology.entries) {
    const from = ports[entry.unit];
    if (!entry.offered || !from) continue;
    const target = anchor(entry.scope);
    const plug = target && landing(target, entry.unit);
    if (!plug) continue;
    cables.push({
      id: `${entry.unit}>${entry.scope}`,
      unit: entry.unit,
      scope: entry.scope,
      d: cablePath(from, plug),
      from,
      plug,
    });
  }

  // ---------------------------------------------------------------- live lines: open per task
  const lines = new Map<string, LineLayout>();
  for (const live of liveLines(m)) {
    const from = ports[live.unit];
    const target = anchor(`node:${live.agent}`);
    if (!from || !target) continue;
    const end = taskById[target]
      ? {
          x: taskById[target].rect.x + 1,
          y: taskById[target].rect.y + S.taskH / 2,
        }
      : landing(target, live.unit);
    if (!end) continue;
    const id = `${live.unit}~${target}`;
    const known = lines.get(id);
    if (known) {
      known.count += 1;
      known.mandate &&= live.mandate;
      // The liveliest state wins for a bundle.
      if (RANK[live.kind] > RANK[known.kind]) known.kind = live.kind;
      continue;
    }
    lines.set(id, {
      id,
      unit: live.unit,
      target,
      kind: live.kind,
      mandate: live.mandate,
      count: 1,
      d: tautPath({ x: from.x + 6, y: from.y }, end),
    });
  }

  // ---------------------------------------------------------------- private jobs to their tasks
  const jobLines: JobLineLayout[] = [];
  for (const job of m.topology.jobs) {
    const from = lanes[job.unit];
    const target = job.task && job.state !== 'terminal' ? anchor(`node:${job.task}`) : null;
    const end = target && from ? landing(target, job.unit) : null;
    if (!from || !target || !end) continue;
    const at = { x: end.x + (taskById[target] ? 1 : 0), y: end.y + (taskById[target] ? 5 : 0) };
    jobLines.push({ id: job.id, task: job.task, waiting: job.state !== 'ready', d: tautPath({ x: from.x + 4, y: from.y }, at) });
  }

  const height = Math.max(machinesBottom, scopesBottom, hub.y + hub.h) + S.pad;
  return {
    width: scopesX + S.scopeW + S.pad,
    height,
    railW,
    columns: { hub: hubX, machines: machinesX, scopes: scopesX },
    hub,
    racks,
    add,
    boxes,
    tasks,
    cables,
    lines: [...lines.values()],
    jobLines,
    cords,
  };
}

const RANK: Record<LiveKind, number> = {
  idle: 0,
  unavailable: 1,
  connecting: 2,
  open: 3,
};

/** Whether two rectangles overlap (touching edges do not count). */
export const overlaps = (a: Rect, b: Rect) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
