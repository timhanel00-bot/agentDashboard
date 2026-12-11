import { describe, expect, it } from 'vitest';
import { filled, limitText, typedMemory, CPU_STEPS } from '../bridge/limits';
import { diff, tableLine, tokens } from './toml';

const FILE = `# HAL
[targets.hal] # main
gpus = ["amd", "nv#1"]
cpus = 16
"""text
[no.table]
end""" x
list = [
  "a = 1",
  2,
]
token_hash = "<hidden 1a2b3c4d>"
on = true
`;

describe('the editor of the gateway files', () => {
  it('colours every line without changing a character', () => {
    const lines = tokens(FILE);
    expect(lines.map((l) => l.map((t) => t.text).join('')).join('\n')).toBe(FILE);
    const tone = (line: number, text: string) => lines[line - 1].find((t) => t.text.includes(text))?.tone;
    expect(tone(2, 'targets.hal')).toBe('table');
    expect(tone(2, 'main')).toBe('comment');
    expect(tone(3, 'gpus')).toBe('key');
    expect(tone(3, 'nv#1')).toBe('string');
    expect(tone(4, '16')).toBe('number');
    expect(tone(6, 'no.table')).toBe('string');
    expect(tone(9, 'a = 1')).toBe('string');
    expect(tone(12, 'hidden')).toBe('hidden');
    expect(tone(13, 'true')).toBe('bool');
    expect(tableLine(FILE, 'targets.hal')).toBe(2);
    expect(tableLine('[a."b".c]', 'a.b')).toBe(1);
  });

  it('shows changed lines with their numbers and what stands around them', () => {
    const before = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i'].join('\n');
    const after = ['a', 'b', 'C', 'd', 'e', 'f', 'g', 'h', 'i', 'j'].join('\n');
    const groups = diff(before, after, 1);
    expect(groups.map((g) => g.map((l) => `${l.kind[0]}${l.text}${l.old ?? '-'}${l.now ?? '-'}`))).toEqual([
      ['sb22', 'dc3-', 'aC-3', 'sd44'],
      ['si99', 'aj-10'],
    ]);
    expect(diff(before, `${before}\n`)).toEqual([]);
  });

  it('puts limits into words and reads what was typed', () => {
    expect(limitText({ cpus: null, memory: null })).toBe('1 core, 20 GB');
    expect(limitText({ cpus: 0, memory: '0' })).toBe('no limit');
    expect(limitText({ cpus: 16, memory: '0' })).toBe('16 cores, all memory');
    expect(['64', '96gb', '0', '10M', 'lots', '1.5G'].map(typedMemory)).toEqual(['64G', '96G', '0', null, null, null]);
    expect([filled(12, CPU_STEPS), filled(0, CPU_STEPS), filled(null, CPU_STEPS)]).toEqual([4, 9, 0]);
  });
});
