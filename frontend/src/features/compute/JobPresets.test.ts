import { describe, expect, it } from 'vitest';
import { unit } from './fixture';
import { draftOf, optionsText, profileName } from './JobPresets';

const preset = {
  id: 'builtin:partition',
  name: 'Other partition',
  profile: 'partition',
  description: '',
  options: [{ key: 'partition', value: 'gpu-a100' }],
  builtin: true,
};

describe('job presets', () => {
  it('says what sbatch gets', () => {
    expect(
      optionsText([
        { key: 'partition', value: 'gpu' },
        { key: 'exclusive', value: true },
        { key: 'constraint', value: ['a100', 'ib'] },
        { key: 'requeue', value: false },
      ]),
    ).toBe('--partition=gpu --exclusive --constraint=a100 --constraint=ib');
    expect(optionsText([])).toBe('no options');
  });

  it('makes a profile name from a preset name', () => {
    expect(profileName('A100 GPUs, 4 h')).toBe('a100-gpus-4-h');
    expect(profileName('--')).toBe('profile');
  });

  it('proposes a name the unit does not have yet', () => {
    const fresh = draftOf(preset, unit({ id: 'rosi' }));
    expect(fresh).toMatchObject({ unit: 'rosi', name: 'partition', editing: false, from: 'Other partition' });
    const taken = unit({
      id: 'rosi',
      job_profiles: [
        { name: 'partition', options: [] },
        { name: 'partition-2', options: [] },
      ],
    });
    expect(draftOf(preset, taken).name).toBe('partition-3');
  });
});
