import { describe, expect, it } from 'vitest';
import { cardSize, compact, sizeScore, type SizeInput } from './size';

const base: SizeInput = { difficulty: null, agents: 1, messages: 0, tokens: 0 };

describe('card size', () => {
  it.each<[string, Partial<SizeInput>, string]>([
    ['a fresh single-agent item', {}, 's'],
    ['an empty item', { agents: 0 }, 's'],
    ['one busy agent', { messages: 12, tokens: 400_000 }, 'm'],
    ['three agents, nothing yet', { agents: 3 }, 'm'],
    ['three agents with real traffic', { agents: 3, messages: 30, tokens: 2_000_000 }, 'l'],
    ['a hard item for one agent', { difficulty: 5 }, 'l'],
    ['a large team at work', { agents: 6, messages: 200, tokens: 20_000_000 }, 'xl'],
    ['hard and busy', { difficulty: 4, agents: 3, messages: 50, tokens: 5_000_000 }, 'xl'],
  ])('%s', (_name, input, size) => {
    expect(cardSize({ ...base, ...input })).toBe(size);
  });

  it('grows monotonically in each input', () => {
    const steps: Record<keyof SizeInput, number[]> = {
      difficulty: [1, 2, 3, 4, 5],
      agents: [0, 1, 2, 3, 5, 8, 13],
      messages: [0, 1, 10, 100, 1000, 10_000],
      tokens: [0, 1e3, 1e5, 1e6, 1e7, 1e8],
    };
    const others: SizeInput[] = [base, { difficulty: 3, agents: 4, messages: 40, tokens: 3e6 }];
    const order = ['s', 'm', 'l', 'xl'];
    for (const other of others) {
      for (const key of Object.keys(steps) as (keyof SizeInput)[]) {
        const scores = steps[key].map((v) => sizeScore({ ...other, [key]: v }));
        const sizes = steps[key].map((v) => order.indexOf(cardSize({ ...other, [key]: v })));
        for (let i = 1; i < scores.length; i++) {
          expect(scores[i]).toBeGreaterThanOrEqual(scores[i - 1]);
          expect(sizes[i]).toBeGreaterThanOrEqual(sizes[i - 1]);
        }
      }
    }
  });

  it('ignores nonsense', () => {
    expect(cardSize({ difficulty: 9, agents: -1, messages: Number.NaN, tokens: -5 })).toBe('l');
  });

  it('writes metrics compactly', () => {
    expect([compact(999), compact(1200), compact(15_000), compact(2_340_000), compact(250_000_000)]).toEqual([
      '999',
      '1.2k',
      '15k',
      '2.3M',
      '250M',
    ]);
  });
});
