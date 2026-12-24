import { describe, expect, it } from 'vitest';
import {
  blind,
  draft,
  fit,
  freeName,
  gpuLimits,
  KIND_PRESETS,
  nodeOf,
  placed,
  ranked,
  sharedUnit,
  sizeWords,
  withKind,
  without,
  withoutKind,
  type JobKinds,
  type Partition,
} from './kinds';
import { laneRows } from './layout';

const shape = (cpus: number, gpus: number, memory_mib: number, count = 1) => ({ cpus, gpus, gpu_type: '', memory_mib, count });
const partition = (name: string, over: Partial<Partition>): Partition => ({
  name,
  up: true,
  time_limit: 2880,
  nodes: 10,
  idle: 0,
  mixed: 0,
  allocated: 10,
  account: '',
  allowed: true,
  kinds: [],
  shapes: [],
  ...over,
});
const gpu = partition('gpu-std', { idle: 1, shapes: [shape(48, 4, 380000, 22), shape(64, 4, 380000, 7)] });
const cpu = partition('cpu-long', { time_limit: 7200, mixed: 8, shapes: [shape(192, 0, 1500000, 29)] });
const quick = partition('cpu-int', { time_limit: 600, idle: 6, shapes: [shape(192, 0, 1500000, 30)] });
const down = partition('archive', { up: false, shapes: [shape(40, 0, 380000, 4)] });
const preset = (id: string) => KIND_PRESETS.find((p) => p.id === id)!;
const none: JobKinds = {
  machine: 'rosi',
  editable: true,
  reason: '',
  units: ['rosi', 'rosi.plain'],
  kinds: [],
  default: '',
  shared: '',
  max_jobs: 8,
};

describe('job kinds', () => {
  it('takes the smallest node of a partition, so a job fits every one', () => {
    expect(nodeOf(gpu, true)).toMatchObject({ cpus: 48, gpus: 4, memory_mib: 380000, count: 29 });
    expect(nodeOf(cpu, true)).toBeNull();
    expect(nodeOf(gpu, false)).toMatchObject({ gpus: 0 });
  });

  it('puts the partitions a preset fits first, of these the ones with idle nodes', () => {
    expect(ranked([down, cpu, gpu, quick], preset('gpu')).map((p) => p.name)).toEqual(['gpu-std', 'cpu-int', 'cpu-long', 'archive']);
    expect(ranked([down, gpu, cpu, quick], preset('cpu')).map((p) => p.name)).toEqual(['cpu-int', 'cpu-long', 'gpu-std', 'archive']);
    expect([fit(cpu, preset('gpu')), fit(down, preset('cpu')), fit(gpu, preset('cpu'))]).toEqual([0, 0, 1]);
  });

  it('makes a kind with GPUs from the node, one without from a slice of it', () => {
    const made = draft(gpu, preset('gpu'), ['gpu'], 'rosi')!;
    expect(made).toMatchObject({
      name: 'gpu-2',
      partition: 'gpu-std',
      node_cpus: 48,
      node_gpus: 4,
      max_gpus: 1,
      max_cpus: 12,
      max_memory_mib: 95000,
      units: ['rosi'],
    });
    expect(sizeWords({ ...made, ...gpuLimits(made, 2) })).toBe('1 GPU, up to 2 · 12 CPUs each');
    const test = draft(quick, preset('test'), [], 'rosi.plain')!;
    expect(test).toMatchObject({
      name: 'test',
      node_cpus: 4,
      node_gpus: 0,
      node_memory_mib: 31250,
      max_cpus: 4,
      max_memory_mib: 31250,
      start_time: '00:10:00',
      max_time: '00:30:00',
    });
    // Never longer than the partition lets a job run.
    expect(draft(quick, preset('cpu'), [], 'rosi')!.max_time).toBe('08:00:00');
    expect(draft(partition('short', { time_limit: 30, shapes: [shape(8, 0, 16000)] }), preset('cpu'), [], 'rosi')).toMatchObject({
      start_time: '00:30:00',
      max_time: '00:30:00',
    });
    expect(freeName('GPU nodes!', [])).toBe('gpu-nodes');
  });

  it('keeps the default and the shared kind through changes', () => {
    const first = draft(quick, preset('cpu'), [], 'rosi.plain')!;
    const one = withKind(none, first);
    expect([one.default, one.shared]).toEqual(['cpu', 'cpu']);
    const kinds = { ...none, ...one } as JobKinds;
    const two = withKind(kinds, draft(gpu, preset('gpu'), ['cpu'], 'rosi')!);
    expect([two.kinds!.map((k) => k.name), two.default, two.shared]).toEqual([['cpu', 'gpu'], 'cpu', 'cpu']);
    const both = { ...none, ...two } as JobKinds;
    expect(without(both)).toEqual([]);
    expect(without(none)).toEqual(['rosi', 'rosi.plain']);
    expect([sharedUnit(both), sharedUnit(none)]).toEqual(['rosi.plain', '']);
    // Placed on a second unit, its default stays; taken from the first, the other one is it.
    const more = placed(both, 'gpu', 'rosi.plain').kinds!;
    expect([more[1].units, more[1].default_unit]).toEqual([['rosi', 'rosi.plain'], 'rosi']);
    expect(withKind(both, { ...(more[1] as JobKinds['kinds'][0]), units: ['rosi.plain'] }).kinds![1].default_unit).toBe('rosi.plain');
    const left = withoutKind(both, 'cpu');
    expect([left.kinds!.map((k) => k.name), left.default, left.shared]).toEqual([['gpu'], 'gpu', '']);
  });

  it('gives a unit one lane per kind, and one that says so where it has none', () => {
    const kinds = { kinds: [{ units: ['rosi'] }, { units: ['rosi', 'rosi.plain'] }] };
    expect(['rosi', 'rosi.plain', 'rosi.docs'].map((u) => laneRows(u, kinds))).toEqual([2, 1, 1]);
    expect([laneRows('rosi', { kinds: [] }), laneRows('rosi', null)]).toEqual([1, 1]);
  });
});

describe('what a partition and an environment let a kind do', () => {
  it('takes the account the partition asks for, and offers none that is closed to the user', () => {
    expect(draft({ ...gpu, account: 'acct-a' }, preset('gpu'), [], 'cluster-a')).toMatchObject({ partition: gpu.name, account: 'acct-a' });
    expect(fit(gpu, preset('gpu'))).toBe(2);
    expect(fit({ ...gpu, allowed: false }, preset('gpu'))).toBe(0);
  });

  it('names the environments that hide the GPU of a GPU kind', () => {
    const units = { 'cluster-a.plain': { gpus: [] }, 'cluster-a.cuda': { gpus: ['nvidia'] } };
    const placedAt = ['cluster-a.plain', 'cluster-a.cuda', 'gone'];
    expect(blind({ node_gpus: 4, units: placedAt }, units)).toEqual(['cluster-a.plain']);
    expect(blind({ node_gpus: 0, units: placedAt }, units)).toEqual([]);
  });
});
