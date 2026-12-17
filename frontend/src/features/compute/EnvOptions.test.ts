import { describe, expect, it } from 'vitest';
import { changedKeys, parseFlags } from './EnvOptions';

describe('docker flags', () => {
  it('takes one flag per line and drops blank lines', () => {
    expect(parseFlags(' --memory-swap=2g \n\n--init\n')).toEqual(['--memory-swap=2g', '--init']);
    expect(parseFlags(' \n ')).toBeNull();
  });

  it('counts a list as changed by its content, not by its identity', () => {
    const before: { docker_args: string[] | null; cpus: number } = { docker_args: ['--init'], cpus: 2 };
    expect(changedKeys(before, { docker_args: ['--init'], cpus: 2 })).toEqual({});
    expect(changedKeys(before, { docker_args: ['--init', '--shm-size=1g'], cpus: 2 })).toEqual({ docker_args: ['--init', '--shm-size=1g'] });
    expect(changedKeys(before, { docker_args: null, cpus: 2 })).toEqual({ docker_args: null });
  });
});
