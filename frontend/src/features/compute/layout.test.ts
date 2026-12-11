import { describe, expect, it } from 'vitest';
import { topology } from './fixture';
import { layout, overlaps, type UiState } from './layout';

const ui: UiState = { collapsed: {}, currentProject: 'project:p', form: null };

describe('the layout of the map', () => {
  it('puts nothing on top of anything else in a column', () => {
    const t = topology();
    const l = layout(t, ui);
    const parent = (scope: string) => t.scopes.find((s) => s.scope.scope === scope)!.parent;
    const racks = [...l.racks.map((r) => r.rect), l.add];
    const tasks = l.tasks.map((t) => t.rect);
    for (const list of [racks, tasks]) {
      list.forEach((a, i) => list.slice(i + 1).forEach((b) => expect(overlaps(a, b)).toBe(false)));
    }
    // Every task stands inside its box, and the columns do not meet.
    for (const task of l.tasks) {
      const box = l.boxes.find((b) => b.id === parent(task.scope))!.rect;
      expect(task.rect.x >= box.x && task.rect.y >= box.y && task.rect.x + task.rect.w <= box.x + box.w).toBe(true);
    }
    expect(l.hub.x + l.hub.w).toBeLessThan(Math.min(...racks.map((r) => r.x)));
    expect(Math.max(...racks.map((r) => r.x + r.w))).toBeLessThan(Math.min(...l.boxes.map((b) => b.rect.x)));
  });

  it('keeps ids and order when the same topology comes again', () => {
    const a = layout(topology(), ui);
    const b = layout(topology(), ui);
    expect(b.racks.map((r) => [r.id, r.modules.map((m) => m.id)])).toEqual([
      ['hal', ['hal', 'hal.cuda', 'hal.rocm']],
      ['rosi', ['rosi']],
    ]);
    expect(b).toEqual(a);
    expect(a.cables.map((c) => c.id).sort()).toEqual(['hal.cuda>node:t3', 'hal.rocm>project:p', 'hal>dashboard']);
  });

  it('shrinks the gaps when the stage is narrow, and makes room for the form', () => {
    const wide = layout(topology(), ui);
    const narrow = layout(topology(), { ...ui, width: wide.width - 120 });
    expect(narrow.width).toBeLessThan(wide.width);
    const form = layout(topology(), { ...ui, form: 'hal' });
    expect(form.racks[0].rect.h).toBeGreaterThan(wide.racks[0].rect.h);
    expect(form.racks[1].rect.y).toBeGreaterThan(wide.racks[1].rect.y);
    const taller = layout(topology(), { ...ui, form: 'hal', formH: 640 });
    expect(taller.racks[0].slot.h).toBe(640);
    expect(taller.add.y).toBeGreaterThan(form.add.y);
  });
});
