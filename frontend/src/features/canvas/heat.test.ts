import { describe, expect, it } from 'vitest';
import type { Channel, Edge } from '../../api/types';
import { heatColour, heatWidth, hottest, type Rgb } from './heat';

const edge = (id: string, channel = 'c') => ({ id, channel, scope: null, a: { node: 'x' }, b: { node: 'y' } }) as Edge;
const channels = { c: { id: 'c', kind: 'static' }, d: { id: 'd', kind: 'dynamic' } } as unknown as Record<string, Channel>;

describe('edge heat', () => {
  it('is grey without messages and has a colour of its own for each step', () => {
    expect(heatColour(0, 10, 'light')).toBeUndefined();
    expect(heatColour(1, 10, 'light')).toBe('rgb(230, 140, 44)');
    expect(heatColour(10, 10, 'light')).toBe('rgb(76, 30, 11)');
    const steps = Array.from({ length: 10 }, (_, i) => heatColour(i + 1, 10, 'dark'));
    expect(new Set(steps).size).toBe(10);
  });

  // Simulated colour vision (Machado 2009, full deficiency), in linear RGB; `normal` is the identity.
  const VISION: Record<string, number[][]> = {
    normal: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
    deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
    tritan: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.3039]],
  };
  const luminance = (colour: string, vision: number[][]) => {
    const rgb = (colour.match(/\d+/g)!.map(Number) as Rgb).map((v) => (v <= 10 ? v / 3294 : ((v / 255 + 0.055) / 1.055) ** 2.4));
    const [r, g, b] = vision.map((row) => Math.max(0, row.reduce((sum, k, i) => sum + k * rgb[i], 0)));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };

  it.each(['light', 'dark'] as const)('keeps its order for every kind of colour vision (%s)', (theme) => {
    for (const vision of Object.values(VISION)) {
      const steps = Array.from({ length: 10 }, (_, i) => luminance(heatColour(i + 1, 10, theme)!, vision));
      for (let i = 1; i < 10; i++) {
        const [lo, hi] = theme === 'light' ? [steps[i], steps[i - 1]] : [steps[i - 1], steps[i]];
        expect((hi + 0.05) / (lo + 0.05)).toBeGreaterThan(1.08);
      }
    }
  });

  it('says the same with the width of the line', () => {
    expect(heatWidth(0, 10)).toBeUndefined();
    expect([1, 10, 40].map((n) => heatWidth(n, 10))).toEqual([2.5, 6, 6]);
  });

  it('stretches the scale once an edge has more than ten messages', () => {
    expect(hottest([edge('1'), edge('2')], channels, { 1: 3 })).toBe(10);
    expect(hottest([edge('1'), edge('2')], channels, { 1: 12, 2: 10 })).toBe(12);
    expect(heatColour(10, 12, 'light')).not.toBe(heatColour(10, 10, 'light'));
  });

  it('leaves dynamic channels and deleted edges out', () => {
    expect(hottest([edge('1', 'd')], channels, { 1: 50, gone: 99 })).toBe(10);
  });
});
