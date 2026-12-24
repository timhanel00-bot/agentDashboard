import { describe, expect, it } from 'vitest';
import {
  formatTime,
  isCalculated,
  mappingBlock,
  optionsOf,
  parseMemory,
  parseTime,
  problems,
  refusal,
  rowProblem,
  rowsOf,
  type Settings,
} from './slurm';

const settings: Settings = {
  jobs: true,
  sbatch: {
    options: [
      { key: 'ntasks-per-node', value: 1 },
      { key: 'constraint', value: 'a100' },
      { key: 'exclusive', value: true },
    ],
    mapping: { 'gpus-per-node': 'gres' },
  },
  srun: { options: [], mapping: {} },
  bundle: { deploy_dir: '', provision_env: [] },
  storage: '/scratch/me/computemcp',
  job_limit: 1,
};

describe('option rows', () => {
  it('turn into the file’s values and back', () => {
    const rows = rowsOf(settings.sbatch.options);
    expect(rows).toEqual([
      { key: 'ntasks-per-node', value: '1' },
      { key: 'constraint', value: 'a100' },
      { key: 'exclusive', value: '' },
    ]);
    expect(optionsOf([...rows, { key: ' ', value: 'dropped' }])).toEqual(settings.sbatch.options);
  });

  it('tells what the request made from what is set', () => {
    const args = ['--partition=gpu', '--time=60', '--gres=gpu:2', '--cpus-per-task=12', '--mem=95000M', '--cpu-bind=none'];
    expect(args.filter(isCalculated)).toEqual(['--gres=gpu:2', '--cpus-per-task=12', '--mem=95000M']);
  });

  it('say what the gateway would refuse', () => {
    const stage = settings.sbatch;
    expect(rowProblem({ key: 'gres', value: 'gpu:2' }, stage)).toContain('--gres');
    expect(rowProblem({ key: 'gres', value: 'gpu:2' }, { mapping: {} })).toBe('');
    expect(rowProblem({ key: 'wrap', value: 'x' }, stage)).toContain('gateway');
    expect(rowProblem({ key: 'partition', value: 'x' }, stage)).toContain('job kind');
    expect(rowProblem({ key: '--time', value: '1' }, stage)).toContain('dashes');
    expect(mappingBlock('cpus-per-node', rowsOf(stage.options))).toBe('');
    expect(mappingBlock('cpus-per-node', [])).toContain('ntasks-per-node = 1');
    expect(mappingBlock('memory-per-node', [{ key: 'mem-per-cpu', value: '2G' }])).toContain('--mem-per-cpu');
    expect(problems(settings, { sbatch: rowsOf(stage.options), srun: [] })).toEqual([]);
    const twice = [...rowsOf(stage.options), { key: 'constraint', value: 'ib' }];
    expect(problems(settings, { sbatch: twice, srun: [] })).toEqual(['sbatch --constraint: Listed twice.']);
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
