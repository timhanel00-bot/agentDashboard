/** Skill size and growth (PLAN.md 11.3, Skill maintenance): pure helpers for the Skills view. */

export interface SizedRevision {
  /** Words of the SKILL.md body in the version this change replaced; null when none existed. */
  words: number | null;
}

export interface Growth {
  /** Oldest known size (the version the oldest recorded change replaced), or null. */
  first: number | null;
  current: number;
  /** Recorded changes. */
  changes: number;
  /** Sizes from oldest to current, for a sparkline. */
  series: number[];
}

/** Revisions come newest first, as the history endpoint returns them. */
export function growthOf(current: number, revisions: SizedRevision[]): Growth {
  const series = [...revisions]
    .reverse()
    .map((r) => r.words)
    .filter((w): w is number => w !== null);
  series.push(current);
  return { first: series.length > 1 ? series[0] : null, current, changes: revisions.length, series };
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** "412 → 655 words over 7 changes", or "655 words, no earlier size recorded". */
export function growthText(g: Growth): string {
  if (g.first === null) return `${plural(g.current, 'word')}, no earlier size recorded`;
  return `${g.first} → ${g.current} words over ${plural(g.changes, 'change')}`;
}

/** "655 words · 3 files" */
export function sizeText(words: number, files: number): string {
  return `${plural(words, 'word')} · ${plural(files, 'file')}`;
}

/** SVG polyline points for a small sparkline of the sizes, or null for fewer than 2 points. */
export function sparkPoints(series: number[], width = 80, height = 18): string | null {
  if (series.length < 2) return null;
  const max = Math.max(...series);
  const min = Math.min(...series);
  const span = max - min || 1;
  return series
    .map((v, i) => {
      const x = (i / (series.length - 1)) * width;
      const y = height - ((v - min) / span) * (height - 2) - 1;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
}
