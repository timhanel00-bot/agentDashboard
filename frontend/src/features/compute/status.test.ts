import { describe, expect, it } from 'vitest';
import { missingSoftware } from '../bridge/GpuNote';
import { unit, topology } from './fixture';
import { apptainerLine, apptainerProblem, blockOf, containerText, duration, stateOf, withModule } from './status';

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

  it('warns when Apptainer cannot start, and is quiet when the dashboard set it up', () => {
    const lines = ['source /etc/profile.d/lmod.sh', 'module load apptainer >&2'];
    const search = { running: false, written: false, docker: true, slurm: false, version: '1.3.4', problem: '', lines: [], modules: [], tried: [], searched: [] };
    const machine = (apptainer: object | null, over = {}) =>
      unit({ id: 'x', name: 'X', runtime: 'apptainer', ...over, apptainer: apptainer && { ...search, ...apptainer } } as never);
    const problem = (m: ReturnType<typeof machine>) => apptainerProblem(m, [m]);
    const failed = { route: 'failed', error: 'exit 1: apptainer not found.' };

    expect(problem(machine(null))).toBeNull();
    expect(problem(machine({ source: 'path' }))).toBeNull();
    const written = machine({ source: 'module', lines, written: true });
    expect(problem(written)).toBeNull();
    expect(apptainerLine(written)).toBe('Apptainer 1.3.4 found as a module: module load apptainer.');

    const none = problem(machine({ searched: ['path', 'module', 'spack'], tried: ['/etc/profile.d/lmod.sh'] }));
    expect(none?.what).toBe('Apptainer cannot start on X.');
    expect(none?.why).toMatch(/PATH and the usual folders, modules and Spack \(\/etc\/profile.d\/lmod.sh\)/);
    expect(none?.todo).toMatch(/provision-env.*docker/);
    expect(problem(machine({ problem: 'The login needs a one-time code.' }))?.what).toMatch(/not known/);
    expect(problem(machine(null, failed))?.what).toBe('Apptainer cannot start on X.');
    // Lines of the user: the found ones are only shown.
    expect(problem(machine({ source: 'module', lines }, { ...failed, setup_lines: ['mine'] }))?.lines).toEqual(lines);
    expect(problem(machine(null, { route: 'failed', error: 'Permission denied' }))).toBeNull();

    expect(withModule(lines, 'apptainer/1.2')).toEqual([lines[0], 'module load apptainer/1.2 >&2']);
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
