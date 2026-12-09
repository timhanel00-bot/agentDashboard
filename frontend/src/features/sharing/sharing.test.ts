import { describe, expect, it } from 'vitest';
import { looksLikePath, normalizePath } from './api';
import { levelChoices } from './ShareView';

describe('sharing helpers', () => {
  it('turns pasted file-manager text and uris into host paths', () => {
    expect(normalizePath('file:///home/u/My%20Data')).toBe('/home/u/My Data');
    expect(normalizePath('x-special/nautilus-clipboard\ncopy\nfile:///home/u/a.txt\n')).toBe('/home/u/a.txt');
    expect(normalizePath(" '/home/u/x' ")).toBe('/home/u/x');
    expect(looksLikePath('/home/u/x')).toBe(true);
    expect(looksLikePath('hello')).toBe(false);
  });

  it('offers the drop level, the project and every project', () => {
    expect(levelChoices({ level: 'task', target: 'a1' }, 'p1')).toEqual([
      { level: 'task', target: 'a1' },
      { level: 'project', target: 'p1' },
      { level: 'shared', target: '' },
    ]);
  });
});
