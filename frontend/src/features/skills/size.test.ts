import { describe, expect, it } from 'vitest';
import { growthOf, growthText, sizeText, sparkPoints } from './size';

describe('skill size', () => {
  it('summarises growth from the oldest known size to now', () => {
    const g = growthOf(655, [{ words: 600 }, { words: 412 }, { words: null }]);
    expect(g.series).toEqual([412, 600, 655]);
    expect(growthText(g)).toBe('412 → 655 words over 3 changes');
  });

  it('says when no earlier size is known', () => {
    expect(growthText(growthOf(1, []))).toBe('1 word, no earlier size recorded');
    expect(sparkPoints([5])).toBeNull();
  });

  it('formats size and a sparkline', () => {
    expect(sizeText(2, 1)).toBe('2 words · 1 file');
    expect(sparkPoints([0, 10], 10, 10)).toBe('0.0,9.0 10.0,1.0');
  });
});
