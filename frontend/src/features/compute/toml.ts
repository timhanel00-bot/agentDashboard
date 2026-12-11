/**
 * What the editor of the gateway's files needs from TOML: colours per line, where a table stands,
 * and a line diff. The colours only guide the eye; whether a text is valid says the server.
 */

export type Tone = 'comment' | 'table' | 'key' | 'string' | 'number' | 'bool' | 'hidden' | 'plain';

export interface Token {
  text: string;
  tone: Tone;
}

const HEADER = /^(\s*)(\[\[?[^\]]*\]\]?)(.*)$/;
const KEY = /^(\s*)((?:[\w-]+|"[^"]*"|'[^']*')(?:\s*\.\s*(?:[\w-]+|"[^"]*"|'[^']*'))*)(\s*=)(.*)$/;
const VALUE =
  /(#.*)|("""|''')|("<hidden [0-9a-f]+>")|("(?:[^"\\]|\\.)*"?|'[^']*'?)|\b(true|false)\b|([+-]?\d[\w.:+-]*)|([^#"'\d+\-tf]+|.)/g;

/** The tokens of every line; strings in three quotes go on over lines. */
export function tokens(text: string): Token[][] {
  let open = '';
  /** Brackets of an array that goes on over lines: a key is not expected there. */
  let depth = 0;
  return text.split('\n').map((line) => {
    const out: Token[] = [];
    const put = (t: string, tone: Tone) => {
      const last = out.at(-1);
      if (!t) return;
      if (last?.tone === tone) last.text += t;
      else out.push({ text: t, tone });
    };
    let rest = line;
    if (open) {
      const end = rest.indexOf(open);
      if (end < 0) return [{ text: line, tone: 'string' }];
      put(rest.slice(0, end + 3), 'string');
      rest = rest.slice(end + 3);
      open = '';
    } else if (depth === 0) {
      const head = HEADER.exec(rest);
      const key = head ? null : KEY.exec(rest);
      if (head) {
        put(head[1], 'plain');
        put(head[2], 'table');
        rest = head[3];
      } else if (key) {
        put(key[1], 'plain');
        put(key[2], 'key');
        put(key[3], 'plain');
        rest = key[4];
      }
    }
    while (rest) {
      VALUE.lastIndex = 0;
      const m = VALUE.exec(rest);
      if (!m) break;
      if (m[2]) {
        const end = rest.indexOf(m[2], m.index + 3);
        if (end < 0) {
          open = m[2];
          put(rest, 'string');
          break;
        }
        put(rest.slice(0, end + 3), 'string');
        rest = rest.slice(end + 3);
        continue;
      }
      if (!m[1] && !m[3] && !m[4]) depth = Math.max(0, depth + count(m[0], '[') - count(m[0], ']'));
      put(m[0], m[1] ? 'comment' : m[3] ? 'hidden' : m[4] ? 'string' : m[5] ? 'bool' : m[6] ? 'number' : 'plain');
      rest = rest.slice(m.index + m[0].length);
    }
    return out;
  });
}

const count = (text: string, char: string) => text.split(char).length - 1;

/** The line (from 1) of `[table]`, or of its first sub-table; null when the text has neither. */
export function tableLine(text: string, table: string): number | null {
  const names = text.split('\n').map((line) => {
    const m = /^\s*\[\[?([^\]]*)\]/.exec(line);
    return m ? m[1].replace(/[\s"']/g, '') : '';
  });
  const exact = names.indexOf(table);
  const at = exact >= 0 ? exact : names.findIndex((n) => n.startsWith(`${table}.`));
  return at >= 0 ? at + 1 : null;
}

export interface DiffLine {
  kind: 'same' | 'add' | 'del';
  text: string;
  /** Line numbers (from 1) in the old and the new text; null where the line is not there. */
  old: number | null;
  now: number | null;
}

/** The changed lines with `context` unchanged ones around them, in groups that belong together. */
export function diff(before: string, after: string, context = 2): DiffLine[][] {
  const a = before.replace(/\n$/, '').split('\n');
  const b = after.replace(/\n$/, '').split('\n');
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const all: DiffLine[] = [];
  for (let i = 0; i < head; i++) all.push({ kind: 'same', text: a[i], old: i + 1, now: i + 1 });
  all.push(...middle(a, b, head, a.length - tail, b.length - tail));
  for (let i = tail; i > 0; i--) {
    all.push({ kind: 'same', text: a[a.length - i], old: a.length - i + 1, now: b.length - i + 1 });
  }
  const near = all.map(() => false);
  all.forEach((line, i) => {
    if (line.kind === 'same') return;
    for (let k = Math.max(0, i - context); k <= Math.min(all.length - 1, i + context); k++) near[k] = true;
  });
  const groups: DiffLine[][] = [];
  all.forEach((line, i) => {
    if (!near[i]) return;
    if (i === 0 || !near[i - 1]) groups.push([]);
    groups.at(-1)!.push(line);
  });
  return groups;
}

/** The longest common lines between `from` and the two ends; a rewrite of thousands of lines is
 * shown as removed and added as a whole. */
function middle(a: string[], b: string[], from: number, endA: number, endB: number): DiffLine[] {
  const n = endA - from;
  const m = endB - from;
  const del = (i: number): DiffLine => ({ kind: 'del', text: a[i], old: i + 1, now: null });
  const add = (j: number): DiffLine => ({ kind: 'add', text: b[j], old: null, now: j + 1 });
  if (!n || !m || n * m > 4_000_000) {
    return [...range(from, endA).map(del), ...range(from, endB).map(add)];
  }
  const best = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      best[i][j] = a[from + i] === b[from + j] ? best[i + 1][j + 1] + 1 : Math.max(best[i + 1][j], best[i][j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[from + i] === b[from + j]) {
      out.push({ kind: 'same', text: a[from + i], old: from + i + 1, now: from + j + 1 });
      i++;
      j++;
    } else if (i < n && (j === m || best[i + 1][j] >= best[i][j + 1])) out.push(del(from + i++));
    else out.push(add(from + j++));
  }
  return out;
}

const range = (from: number, to: number) => Array.from({ length: Math.max(0, to - from) }, (_, i) => from + i);
