import { describe, expect, it } from 'vitest';
import { dropEffect, effective, liveLines, model, rails, taskDots } from './derive';
import { mandate, topology } from './fixture';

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
    expect(taskDots(m, 't1')).toEqual([{ unit: 'hal.rocm', open: true, excluded: false, mandate: false }]);
    expect(dropEffect(m, 'hal.rocm', 'node:g')).toEqual({ kind: 'already', from: 'project:p' });
    expect(dropEffect(m, 'hal', 'node:t1')).toEqual({ kind: 'offer' });
    expect(liveLines(m)).toEqual([{ unit: 'hal.rocm', agent: 't1', kind: 'open', mandate: false }]);
  });

  it('tells access of an agent that manages the machine from an offer', () => {
    const t = topology();
    // t3 manages HAL: it looks after CUDA, closed now, and has ROCm open for that.
    t.mandates = [mandate({ agent: 't3', access: ['hal.cuda', 'hal.rocm'] })];
    t.entries = t.entries.filter((e) => e.unit !== 'hal.cuda' && e.unit !== 'hal.rocm');
    t.units[1].open = [{ agent: 't3', name: 'three', project: 'P', state: 'Open', active: true, by_mandate: true }];
    const managed = model(t);
    expect(taskDots(managed, 't3').filter((d) => d.mandate)).toEqual([
      { unit: 'hal.rocm', open: true, excluded: false, mandate: true },
      { unit: 'hal.cuda', open: false, excluded: false, mandate: true },
    ]);
    expect(taskDots(managed, 't2').some((d) => d.mandate)).toBe(false);
    expect(liveLines(managed)).toEqual([{ unit: 'hal.rocm', agent: 't3', kind: 'open', mandate: true }]);
  });
});
