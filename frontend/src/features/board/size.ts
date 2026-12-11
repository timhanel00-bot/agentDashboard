/**
 * How big a task card is: it says how big the work is, from what was projected (difficulty)
 * and what happened (members, messages, the token estimate). A pure function, so the board
 * stays calm: a card grows only when one of its inputs grows.
 *
 * score = (difficulty - 1) + (agents - 1) + log10(1 + messages) + log10(1 + tokens / 10 000)
 *
 * Messages and tokens count logarithmically: ten times the traffic is one step, not ten. A
 * fresh item with one agent scores 0 (`s`); three agents alone score 2 (`m`), and real traffic
 * on top (30 messages, 2 M tokens read: +1.5 and +2.3) makes it `l`.
 */

export type CardSize = 's' | 'm' | 'l' | 'xl';

export interface SizeInput {
  /** 1..5, null while nobody judged it (counts as 1). */
  difficulty: number | null;
  agents: number;
  messages: number;
  /** The estimate of tokens read. */
  tokens: number;
}

/** Lower bounds of `m`, `l` and `xl`. */
export const THRESHOLDS = { m: 2, l: 4, xl: 6.5 } as const;

/** Grid spans (columns × rows) of each size. */
export const SPANS: Record<CardSize, { cols: number; rows: number }> = {
  s: { cols: 1, rows: 1 },
  m: { cols: 2, rows: 1 },
  l: { cols: 2, rows: 2 },
  xl: { cols: 3, rows: 2 },
};

const positive = (n: number) => (Number.isFinite(n) && n > 0 ? n : 0);

export function sizeScore({ difficulty, agents, messages, tokens }: SizeInput): number {
  const d = Math.min(5, Math.max(1, difficulty ?? 1));
  return (
    (d - 1) +
    Math.max(0, positive(agents) - 1) +
    Math.log10(1 + positive(messages)) +
    Math.log10(1 + positive(tokens) / 10_000)
  );
}

export function cardSize(input: SizeInput): CardSize {
  const score = sizeScore(input);
  if (score >= THRESHOLDS.xl) return 'xl';
  if (score >= THRESHOLDS.l) return 'l';
  if (score >= THRESHOLDS.m) return 'm';
  return 's';
}

/** "1.2k", "3.4M": the metrics on a card. */
export function compact(n: number): string {
  if (n < 1000) return String(Math.round(n));
  const units = [
    [1e9, 'G'],
    [1e6, 'M'],
    [1e3, 'k'],
  ] as const;
  for (const [step, unit] of units) {
    if (n >= step) {
      const v = n / step;
      return `${v >= 100 ? Math.round(v) : v.toFixed(1).replace(/\.0$/, '')}${unit}`;
    }
  }
  return String(n);
}
