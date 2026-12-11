import { describe, expect, it } from 'vitest';
import { dropEffect, effective, liveLines, model, rails, taskDots } from './derive';
import { topology } from './fixture';

describe('the offers of the map', () => {
  const m = model(topology());

  it('lets the nearest scope decide and never passes a machine on to its environments', () => {
    expect(effective(m, 'hal', 'node:t3')).toEqual({ offered: true, origin: 'dashboard' });
    expect(effective(m, 'hal', 'node:t1')).toEqual({ offered: false, origin: 'node:g' });
    // Offered to the dashboard, HAL gives nothing to hal.cuda: an environment is a unit of its own.
    expect(effective(m, 'hal.cuda', 'node:t1')).toEqual({ offered: false, origin: null });
    expect(effective(m, 'hal.cuda', 'node:t3').offered).toBe(true);
  });

  it('draws own, inherited and left-out rails', () => {
    const at = (scope: string) => rails(m, scope).map((r) => `${r.unit}:${r.kind}`);
    expect(at('dashboard')).toEqual(['hal:own']);
    expect(at('project:p')).toEqual(['hal:inherited', 'hal.rocm:own']);
    expect(at('node:g')).toEqual(['hal:excluded', 'hal.rocm:inherited']);
  });

  it('marks tasks and drops', () => {
    expect(taskDots(m, 't1')).toEqual([{ unit: 'hal.rocm', open: true, excluded: false }]);
    expect(dropEffect(m, 'hal.rocm', 'node:g')).toEqual({ kind: 'already', from: 'project:p' });
    expect(dropEffect(m, 'hal', 'node:t1')).toEqual({ kind: 'offer' });
    expect(liveLines(m)).toEqual([{ unit: 'hal.rocm', agent: 't1', kind: 'open' }]);
  });
});
