import { describe, expect, it } from 'vitest';
import {
  formatTime,
  mappingBlock,
  optionsOf,
  parseMemory,
  parseTime,
  problems,
  refusal,
  renderOptions,
  rowProblem,
  rowsOf,
  type Settings,
} from './slurm';

const settings: Settings = {
  jobs: true,
  node: { cpus: 24, gpus: 4, memory: '378000M' },
  allocation: { single_node: 'gpu-proportional', multi_node: 'exclusive', max_nodes: 2, default_cpus: null },
  sbatch: {
    account: 'proj-42',
    options: [
      { key: 'partition', value: 'gpu' },
      { key: 'ntasks-per-node', value: 1 },
      { key: 'constraint', value: ['a100', 'ib'] },
      { key: 'requeue', value: true },
    ],
    mapping: { 'gpus-per-node': 'gres' },
  },
  srun: { account: '', options: [], mapping: {} },
  bundle: { deploy_dir: '', provision_env: [] },
  job_limit: 1,
};

describe('option rows', () => {
  it('turn into the file’s values and back, and render as computeMCP does', () => {
    const rows = rowsOf(settings.sbatch.options);
    expect(rows).toEqual([
      { key: 'partition', value: 'gpu' },
      { key: 'ntasks-per-node', value: '1' },
      { key: 'constraint', value: 'a100' },
      { key: 'constraint', value: 'ib' },
      { key: 'requeue', value: '' },
    ]);
    expect(optionsOf([...rows, { key: ' ', value: 'dropped' }])).toEqual(settings.sbatch.options);
    expect(renderOptions(settings.sbatch)).toEqual([
      '--account=proj-42',
      '--partition=gpu',
      '--ntasks-per-node=1',
      '--constraint=a100',
      '--constraint=ib',
      '--requeue',
    ]);
  });

  it('say what the gateway would refuse', () => {
    const stage = settings.sbatch;
    expect(rowProblem({ key: 'gres', value: 'gpu:2' }, stage)).toContain('--gres');
    expect(rowProblem({ key: 'gres', value: 'gpu:2' }, { mapping: {} })).toBe('');
    expect(rowProblem({ key: 'Wrap', value: 'x' }, stage)).toContain('gateway');
    expect(rowProblem({ key: '--time', value: '1' }, stage)).toContain('dashes');
    expect(mappingBlock('cpus-per-node', rowsOf(stage.options))).toBe('');
    expect(mappingBlock('cpus-per-node', [])).toContain('ntasks-per-node = 1');
    expect(mappingBlock('memory-per-node', [{ key: 'mem-per-cpu', value: '2G' }])).toContain('--mem-per-cpu');
    expect(problems(settings, { sbatch: rowsOf(stage.options), srun: [] })).toEqual([]);
    expect(problems({ ...settings, sbatch: { account: '', options: [], mapping: {} } }, { sbatch: [], srun: [] })[0]).toContain(
      'at least one',
    );
  });
});

describe('Slurm formats', () => {
  it('time and memory', () => {
    expect(['90', '01:30:00', '1-12', '2-00:00:00'].map(parseTime)).toEqual([90, 90, 2160, 2880]);
    expect([90, 1440 + 60].map(formatTime)).toEqual(['01:30:00', '1-01:00:00']);
    expect(['378000M', '384G', '384GiB', '2T', '512'].map(parseMemory)).toEqual([378000, 393216, 393216, 2097152, 512]);
    expect(parseMemory('lots')).toBeNull();
  });

  it('reads the field of a refusal', () => {
    expect(refusal(new Error('{"message":"exceed max-nodes = 2","field":"nodes"}'))).toEqual({
      message: 'exceed max-nodes = 2',
      field: 'nodes',
    });
    expect(refusal(new Error('no gateway'))).toEqual({ message: 'no gateway', field: '' });
  });
});
