/**
 * Job kinds (pure): what a machine's environments may submit. A kind is one Slurm partition with
 * the size of a job; a kind with GPUs starts a job with one GPU and its share of the node, a
 * kind without gives a job a fixed slice of a node. The shelf's presets say what to look for in
 * the partitions the cluster reports; `draft` makes the kind for one of them.
 */
import type { Schemas } from '../../api/types';
import { formatTime, memoryWords, timeWords, parseTime } from './slurm';

export type JobKind = Schemas['JobKind-Output'];
export type JobKinds = Schemas['JobKinds'];
export type JobKindsUpdate = Schemas['JobKindsUpdate'];
export type Partition = Schemas['Partition'];
export type Shape = Schemas['NodeShape'];

export interface KindPreset {
  id: string;
  /** On the cartridge. */
  short: string;
  tag: string;
  title: string;
  /** Wants nodes with GPUs, without, or takes what the partition has. */
  gpu: boolean | null;
  /** CPUs of a job without GPUs. */
  cpus: number;
  /** Minutes a job starts with, and the most it may ask for. */
  start: number;
  most: number;
}

export const KIND_PRESETS: KindPreset[] = [
  {
    id: 'gpu',
    short: 'GPU',
    tag: '1 GPU',
    title: 'A job with one GPU and its share of the node',
    gpu: true,
    cpus: 0,
    start: 60,
    most: 480,
  },
  {
    id: 'cpu',
    short: 'CPU',
    tag: '8 CPUs',
    title: 'A job with 8 CPUs and their share of the memory',
    gpu: false,
    cpus: 8,
    start: 60,
    most: 480,
  },
  {
    id: 'test',
    short: 'Test',
    tag: '10 min',
    title: 'A short job to try something, on a partition that starts quickly',
    gpu: false,
    cpus: 4,
    start: 10,
    most: 30,
  },
  {
    id: 'custom',
    short: 'Custom',
    tag: 'any',
    title: 'Pick a partition and set the size yourself',
    gpu: null,
    cpus: 8,
    start: 60,
    most: 240,
  },
];

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** One colour per kind, the same on its lane, its chips and its panel. */
export const kindColour = (name: string) => `hsl(${(hash(name) % 12) * 30 + 15} 58% 58%)`;

/** The environments of a GPU kind whose containers do not see the GPUs Slurm gives the job. */
export const blind = (kind: Pick<JobKind, 'node_gpus' | 'units'>, units: Record<string, { gpus: string[] } | undefined>): string[] =>
  hasGpus(kind) ? kind.units.filter((u) => units[u] && !units[u]?.gpus.length) : [];

export const hasGpus = (kind: Pick<JobKind, 'node_gpus'>) => kind.node_gpus > 0;

/** The job kinds of a unit's machine; null for a machine without Slurm jobs. */
export function kindsOf(all: JobKinds[] | undefined, unit: { id: string; parent?: string | null }): JobKinds | null {
  return all?.find((k) => k.machine === (unit.parent ?? unit.id)) ?? null;
}

/** The kinds a unit's jobs may be of. */
export const placedOn = (kinds: JobKinds | null, unit: string): JobKind[] => kinds?.kinds.filter((k) => k.units.includes(unit)) ?? [];

/** What a job of the kind gets, in words. */
export function sizeWords(kind: JobKind): string {
  if (hasGpus(kind)) {
    const cpus = Math.floor(kind.node_cpus / kind.node_gpus);
    const most = kind.max_gpus > 1 ? `, up to ${kind.max_gpus}` : '';
    return `1 GPU${most} · ${cpus} CPUs each`;
  }
  return `${kind.node_cpus} CPU${kind.node_cpus === 1 ? '' : 's'} · ${memoryWords(kind.node_memory_mib)}`;
}

export const timeRange = (kind: JobKind) => {
  const start = parseTime(kind.start_time);
  const most = parseTime(kind.max_time);
  return start === null || most === null ? '' : start === most ? timeWords(start) : `${timeWords(start)}, up to ${timeWords(most)}`;
};

/** The node every job of a partition fits on: with GPUs when there are such nodes and the kind
 * wants them, and of several shapes the smallest in each dimension. */
export function nodeOf(partition: Partition, gpu: boolean | null): Shape | null {
  const withGpus = partition.shapes.filter((s) => s.gpus > 0);
  const shapes = gpu === false ? partition.shapes : gpu === true ? withGpus : withGpus.length ? withGpus : partition.shapes;
  if (!shapes.length) return null;
  const least = (pick: (s: Shape) => number) => Math.min(...shapes.map(pick));
  return {
    cpus: least((s) => s.cpus),
    gpus: gpu === false ? 0 : least((s) => s.gpus),
    gpu_type: shapes[0].gpu_type,
    memory_mib: least((s) => s.memory_mib),
    count: shapes.reduce((n, s) => n + s.count, 0),
  };
}

/** Whether a preset can run on the partition, and how well: 2 fits, 1 runs, 0 cannot. */
export function fit(partition: Partition, preset: KindPreset): 0 | 1 | 2 {
  const node = nodeOf(partition, preset.gpu);
  if (!partition.up || !partition.allowed || !node || node.cpus < 1 || node.memory_mib < 1) return 0;
  if (preset.gpu === true) return node.gpus > 0 ? 2 : 0;
  if (partition.time_limit !== null && partition.time_limit !== undefined && partition.time_limit < preset.start) return 1;
  // A job without GPUs on nodes that have them takes CPUs away from GPU jobs.
  return preset.gpu === false && partition.shapes.some((s) => s.gpus > 0) ? 1 : 2;
}

/** The partitions for a preset: those that fit first, of these the ones with idle nodes. */
export function ranked(partitions: Partition[], preset: KindPreset): Partition[] {
  const free = (p: Partition) => p.idle * 2 + p.mixed;
  return [...partitions].sort((a, b) => fit(b, preset) - fit(a, preset) || free(b) - free(a) || a.name.localeCompare(b.name));
}

/** A name for a new kind that no other kind of the machine has. */
export function freeName(base: string, taken: string[]): string {
  const clean =
    base
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 28) || 'jobs';
  if (!taken.includes(clean)) return clean;
  for (let n = 2; ; n++) if (!taken.includes(`${clean}-${n}`)) return `${clean}-${n}`;
}

/** A job without GPUs: `cpus` of the node and their share of its memory. */
export function slice(node: Pick<Shape, 'cpus' | 'memory_mib'>, cpus: number): { cpus: number; memory_mib: number } {
  const take = Math.max(1, Math.min(cpus, node.cpus));
  return {
    cpus: take,
    memory_mib: Math.max(1, Math.floor((node.memory_mib * take) / node.cpus)),
  };
}

/** The kind a preset makes on a partition. */
export function draft(partition: Partition, preset: KindPreset, taken: string[], unit: string): JobKind | null {
  const node = nodeOf(partition, preset.gpu);
  if (!node) return null;
  const limit = partition.time_limit ?? Infinity;
  const most = Math.min(preset.most, limit);
  const times = {
    start_time: formatTime(Math.min(preset.start, most)),
    max_time: formatTime(most),
  };
  const base = {
    partition: partition.name,
    account: partition.account,
    qos: '',
    units: [unit],
    default_unit: unit,
    job_limit: null,
    ...times,
  };
  if (node.gpus > 0) {
    return {
      ...base,
      name: freeName(preset.id === 'custom' ? partition.name : preset.id, taken),
      node_cpus: node.cpus,
      node_gpus: node.gpus,
      node_memory_mib: node.memory_mib,
      ...gpuLimits(
        {
          node_cpus: node.cpus,
          node_gpus: node.gpus,
          node_memory_mib: node.memory_mib,
        },
        1,
      ),
    };
  }
  const size = slice(node, preset.cpus);
  return {
    ...base,
    name: freeName(preset.id === 'custom' ? partition.name : preset.id, taken),
    node_cpus: size.cpus,
    node_gpus: 0,
    node_memory_mib: size.memory_mib,
    max_cpus: size.cpus,
    max_gpus: 0,
    max_memory_mib: size.memory_mib,
  };
}

/** The most a job with up to `gpus` GPUs may ask for: their share of the node. */
export function gpuLimits(node: Pick<JobKind, 'node_cpus' | 'node_gpus' | 'node_memory_mib'>, gpus: number) {
  const most = Math.max(1, Math.min(gpus, node.node_gpus));
  return {
    max_gpus: most,
    max_cpus: Math.floor(node.node_cpus / node.node_gpus) * most,
    max_memory_mib: Math.floor(node.node_memory_mib / node.node_gpus) * most,
  };
}

/** A kind without GPUs with another size. */
export function resized(kind: JobKind, cpus: number, memory_mib: number): JobKind {
  return {
    ...kind,
    node_cpus: cpus,
    max_cpus: cpus,
    node_memory_mib: memory_mib,
    max_memory_mib: memory_mib,
  };
}

const update = (kinds: JobKinds, list: JobKind[], rest: Partial<JobKindsUpdate> = {}): JobKindsUpdate => {
  const names = list.map((k) => k.name);
  const keep = (name: string) => (names.includes(name) ? name : '');
  return {
    max_jobs: kinds.max_jobs,
    // A kind runs in one environment at least, and its default is one of them.
    kinds: list.map((k) => (k.units.includes(k.default_unit) ? k : { ...k, default_unit: k.units[0] ?? '' })),
    default: keep(rest.default ?? kinds.default) || names[0] || '',
    shared: keep(rest.shared ?? kinds.shared),
    ...(rest.max_jobs ? { max_jobs: rest.max_jobs } : {}),
  };
};

/** The machine's kinds with `kind` added or changed (`was`: its name before). The first kind of
 * a machine is its default and the kind of its shared job. */
export function withKind(kinds: JobKinds, kind: JobKind, was = kind.name, rest: Partial<JobKindsUpdate> = {}): JobKindsUpdate {
  const known = kinds.kinds.some((k) => k.name === was);
  const list = known ? kinds.kinds.map((k) => (k.name === was ? kind : k)) : [...kinds.kinds, kind];
  const renamed = (name: string) => (name === was ? kind.name : name);
  const first = kinds.kinds.length === 0;
  return update(kinds, list, {
    default: renamed(rest.default ?? kinds.default),
    shared: first && rest.shared === undefined ? kind.name : renamed(rest.shared ?? kinds.shared),
    max_jobs: rest.max_jobs,
  });
}

export const withoutKind = (kinds: JobKinds, name: string): JobKindsUpdate =>
  update(
    kinds,
    kinds.kinds.filter((k) => k.name !== name),
  );

/** A kind placed on one more unit. */
export function placed(kinds: JobKinds, name: string, unit: string): JobKindsUpdate {
  return update(
    kinds,
    kinds.kinds.map((k) => (k.name === name ? { ...k, units: [...new Set([...k.units, unit])] } : k)),
  );
}

/** The unit the machine's shared job runs in; '' when no kind is for it. */
export const sharedUnit = (kinds: JobKinds | null): string => {
  const kind = kinds?.kinds.find((k) => k.name === kinds.shared);
  return kind ? kind.default_unit || kind.units[0] : '';
};

/** Units of the machine whose jobs are refused because no kind is placed on them. */
export const without = (kinds: Pick<JobKinds, 'kinds' | 'units'>): string[] =>
  kinds.units.filter((u) => !kinds.kinds.some((k) => k.units.includes(u)));

/** What a partition's nodes are, in words: "4 GPUs · 48 CPUs · 371 GiB". */
export function shapeWords(shape: Shape): string {
  const parts = [
    shape.gpus ? `${shape.gpus} GPU${shape.gpus === 1 ? '' : 's'}${shape.gpu_type ? ` (${shape.gpu_type})` : ''}` : '',
    `${shape.cpus} CPUs`,
    memoryWords(shape.memory_mib),
  ];
  return parts.filter(Boolean).join(' · ');
}

/** "3 idle of 29", "all 29 busy". */
export function loadWords(p: Partition): string {
  if (!p.up) return 'down';
  if (p.idle) return `${p.idle} idle of ${p.nodes}`;
  if (p.mixed) return `${p.mixed} of ${p.nodes} have room`;
  return p.nodes ? `all ${p.nodes} busy` : 'no nodes';
}
