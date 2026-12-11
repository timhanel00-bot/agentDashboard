/** CPUs and memory of a container as the gateway's files have them: words, steps, parsing. */

/** null: not set in the file; 0 and "0": no limit. */
export interface LimitValues {
  cpus: number | null;
  memory: string | null;
}

export const NO_LIMIT: LimitValues = { cpus: 0, memory: '0' };

/** computeMCP's own values for a container without any. */
export const DEFAULT_WORDS = { cpus: '1 core', memory: '20 GB' };

export const CPU_STEPS = [1, 2, 4, 8, 16, 32, 64, 128, 0];
export const MEMORY_STEPS = ['4G', '8G', '16G', '32G', '64G', '128G', '256G', '512G', '0'];

const MIB: Record<string, number> = { K: 1 / 1024, M: 1, G: 1024, T: 1024 * 1024 };

/** MiB of a memory value (a bare number is MiB, as computeMCP reads it); null when it is none. */
export function memoryMib(text: string): number | null {
  const m = /^(\d+)\s*(?:([KMGT])(?:i?B)?)?$/i.exec(text.trim());
  return m ? Number(m[1]) * MIB[(m[2] ?? 'M').toUpperCase()] : null;
}

export function cpuWords(cpus: number | null): string {
  if (cpus === null) return DEFAULT_WORDS.cpus;
  return cpus === 0 ? 'no limit' : `${cpus} core${cpus === 1 ? '' : 's'}`;
}

export function memoryText(memory: string | null): string {
  if (memory === null) return DEFAULT_WORDS.memory;
  const mib = memoryMib(memory);
  if (mib === null) return memory;
  if (mib === 0) return 'no limit';
  if (mib >= 1024) return `${Math.round((mib / 1024) * 10) / 10} GB`;
  return `${Math.round(mib)} MB`;
}

/** Both in one line: "16 cores, 64 GB", "no limit". */
export function limitText(v: LimitValues): string {
  const cpus = cpuWords(v.cpus);
  const memory = memoryText(v.memory);
  if (cpus === 'no limit' && memory === 'no limit') return 'no limit';
  return `${cpus === 'no limit' ? 'all cores' : cpus}, ${memory === 'no limit' ? 'all memory' : memory}`;
}

/** What the user typed as memory, in the file's form ("64" means GB); null when it is none, or
 * too little for a container to start. */
export function typedMemory(text: string): string | null {
  const t = text.trim().replace(/\s+/g, '');
  const value = /^\d+$/.test(t) && t !== '0' ? `${Number(t)}G` : t.toUpperCase().replace(/I?B$/, '');
  if (value === '0') return value;
  const mib = /^[1-9]\d*[KMGT]$/.test(value) ? memoryMib(value) : null;
  return mib !== null && mib >= 256 ? value : null;
}

/** How many steps of a ladder a value fills (the last step, no limit, fills all). */
export function filled(value: number | null, steps: number[]): number {
  if (value === null) return 0;
  if (value === 0) return steps.length;
  return steps.filter((s) => s !== 0 && s <= value).length;
}
