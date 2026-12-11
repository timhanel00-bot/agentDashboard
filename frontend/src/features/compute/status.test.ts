import { describe, expect, it } from 'vitest';
import { missingSoftware } from '../bridge/GpuNote';
import { unit, topology } from './fixture';
import { blockOf, containerText, duration, runtimeHint, stateOf } from './status';

describe('the words of the Map', () => {
  it('says how long a container runs, and never more than it knows', () => {
    expect(duration(42_000)).toBe('42 s');
    expect(duration(72 * 60_000)).toBe('1 h 12 min');
    expect(duration(51 * 3600_000)).toBe('2 d 3 h');
    const now = Date.parse('2026-01-01T11:12:00Z');
    expect(stateOf(unit({ id: 'a', route: 'connected', connected_since: '2026-01-01T10:00:00Z' }), now).text).toBe('running · 1 h 12 min');
    expect(stateOf(unit({ id: 'a' }), now).text).toBe('stopped or not created yet');
    expect(stateOf(unit({ id: 'a', second_factor: true, login: 'waiting' }), now).text).toBe('needs your code');
    expect(stateOf(unit({ id: 'a', configured: false }), now).text).toBe('not set up');
  });

  it('helps when a host has no Apptainer, and only then', () => {
    expect(runtimeHint('connect failed: apptainer not found on login1: no module provides it; see provision-env')).toMatch(/setup lines/);
    expect(runtimeHint('apptainer not found on login1: none')).not.toMatch(/newer computeMCP/);
    expect(runtimeHint('exit 1: apptainer not found.')).toMatch(/setup lines.*newer computeMCP/);
    expect(runtimeHint('Permission denied (publickey)')).toBeNull();
  });

  it('names why a machine takes no environment', () => {
    const gateway = topology().gateway;
    const hal = unit({ id: 'hal', can_have_environments: true, own_file: true });
    expect(blockOf(gateway, hal, 'hal')).toBeNull();
    expect(blockOf({ ...gateway, environments: false }, hal, 'hal')?.kind).toBe('update');
    expect(blockOf(gateway, unit({ id: 'hal', configured: false }), 'hal')?.kind).toBe('missing');
    expect(blockOf(gateway, unit({ id: 'hal' }), 'hal')?.text).toContain('not a file of its own');
  });

  it('tells a kept container from a fresh one', () => {
    const hal = unit({ id: 'hal', runtime: 'docker', home: '$HOME/c/hal/home' });
    expect(containerText(hal, 'hal').join(' ')).toBe(
      'Kept between connections. It was created once from ubuntu:24.04; what is installed in it stays until the container is removed on hal. Its home directory is $HOME/c/hal/home on hal and is kept in any case.',
    );
    expect(containerText(unit({ id: 'r', runtime: 'apptainer' }), 'r')).toEqual(['Built once from ubuntu:24.04 and reused.']);
  });

  it('names the GPU software a preset image does not bring', () => {
    expect(missingSoftware('nvidia/cuda:13.5.1-devel-ubuntu24.04', ['nvidia', 'amd'])).toEqual(['ROCm/HIP for AMD']);
    expect(missingSoftware('my/own:image', ['amd'])).toEqual([]);
  });
});
