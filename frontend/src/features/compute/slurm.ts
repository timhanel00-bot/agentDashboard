/**
 * A machine's Slurm settings as the sheet edits them (pure): option rows and the values the
 * gateway's file holds, how a stage renders (computeMCP 11), the conflicts it refuses, Slurm's
 * time and memory formats, and the colour of a task's jobs.
 */
import type { Schemas } from '../../api/types';

export type Settings = Schemas['SlurmSettings-Output'];
export type Stage = Schemas['SlurmStage-Output'];
export type Option = Schemas['SlurmOption'];
export type OptionValue = Option['value'];
export type MappingKey = keyof Stage['mapping'];
export type SlurmConfig = Schemas['SlurmConfig'];
export type Preview = Schemas['SlurmPreview'];
export type Plan = Schemas['SlurmPlan'];
export type Job = Schemas['SlurmJob'];
export type Request = Schemas['AllocationRequest'];
export type Mode = NonNullable<Request['mode']>;

/** One editable option: `value` '' is a bare flag (`--key`). */
export interface Row {
  key: string;
  value: string;
}

/** Owned by the gateway's helper, or keys of their own in a stage table. */
export const RESERVED = ['parsable', 'quiet', 'wrap', 'account', 'mapping'];

/** The calculated fields, what each can be passed as, and what sbatch gets without a mapping. */
export const MAPPING: { key: MappingKey; label: string; values: string[]; fallback: string }[] = [
  { key: 'nodes', label: 'Nodes', values: ['nodes'], fallback: '--nodes=N' },
  { key: 'gpus-per-node', label: 'GPUs per node', values: ['gres', 'gpus-per-node'], fallback: '--gpus-per-node=N' },
  { key: 'cpus-per-node', label: 'CPUs per node', values: ['cpus-per-task'], fallback: '--cpus-per-task=N (one task per node)' },
  { key: 'memory-per-node', label: 'Memory per node', values: ['mem'], fallback: '--mem=NM' },
  { key: 'exclusive', label: 'Whole node', values: ['exclusive'], fallback: '--exclusive when the plan is exclusive' },
];

/** What a mapped value looks like on the command line. */
export function mappedText(key: MappingKey, value: string): string {
  if (key === 'gpus-per-node' && value === 'gres') return '--gres=gpu:N';
  if (key === 'exclusive') return '--exclusive';
  if (key === 'memory-per-node') return '--mem=NM';
  return `--${value}=N`;
}

/** Manual options of the same stage that a mapping of the field conflicts with. */
export const CONFLICTS: Partial<Record<MappingKey, string[]>> = {
  nodes: ['nodes', 'n'],
  'gpus-per-node': ['gres', 'gpus', 'gpus-per-task', 'gpus-per-node'],
  'memory-per-node': ['mem', 'mem-per-cpu'],
  exclusive: ['exclusive'],
};

export const MODES: { value: Mode; label: string; text: string }[] = [
  { value: 'gpu-proportional', label: 'GPU share', text: 'Ask for GPUs; CPUs and memory follow in proportion to the node.' },
  { value: 'cpu-proportional', label: 'CPU share', text: 'Ask for CPUs; memory follows in proportion. For CPU-only nodes.' },
  { value: 'full', label: 'Whole node', text: 'All CPUs, GPUs and memory of the node.' },
  { value: 'exclusive', label: 'Exclusive', text: 'The whole node, and nobody else’s job on it (--exclusive).' },
];

export const MULTI_MODES = MODES.filter((m) => m.value === 'full' || m.value === 'exclusive');

const OPTION = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** The rows of a stage's options: one row per value of a list. */
export function rowsOf(options: Option[]): Row[] {
  const rows: Row[] = [];
  for (const { key, value } of options) {
    if (value === false) continue;
    const items = Array.isArray(value) ? value : [value];
    for (const item of items) rows.push({ key, value: item === true ? '' : String(item) });
  }
  return rows;
}

/** The options of rows, as the file holds them: rows of one key make a list, whole numbers
 * stay numbers, an empty value is a flag. Rows without a key are left out. */
export function optionsOf(rows: Row[]): Option[] {
  const values = new Map<string, (string | number)[]>();
  for (const row of rows) {
    const key = row.key.trim();
    if (!key) continue;
    const text = row.value.trim();
    const value = /^-?\d{1,15}$/.test(text) ? Number(text) : text;
    values.set(key, [...(values.get(key) ?? []), value]);
  }
  return [...values].map(([key, items]) => {
    if (items.length > 1) return { key, value: items };
    return { key, value: items[0] === '' ? true : items[0] };
  });
}

/** What a stage's manual part renders to: `--account` first, then the options in order. */
export function renderOptions(stage: Pick<Stage, 'account' | 'options'>): string[] {
  const out = stage.account ? [`--account=${stage.account}`] : [];
  for (const { key, value } of stage.options) {
    if (value === false) continue;
    if (value === true) out.push(`--${key}`);
    else if (Array.isArray(value)) out.push(...value.map((v) => `--${key}=${v}`));
    else out.push(String(value) === '' ? `--${key}` : `--${key}=${value}`);
  }
  return out;
}

/** Why a row cannot stay as it is ('' when it can). */
export function rowProblem(row: Row, stage: Pick<Stage, 'mapping'>): string {
  const key = row.key.trim();
  if (!key) return row.value.trim() ? 'Give the option a name.' : '';
  if (key.startsWith('-')) return 'Without the leading dashes.';
  if (!OPTION.test(key)) return 'Letters, digits, - and _ only.';
  if (RESERVED.includes(key.toLowerCase()))
    return key.toLowerCase() === 'account' ? 'The account has a field of its own.' : 'The gateway sets this one itself.';
  for (const [field, names] of Object.entries(CONFLICTS)) {
    if (names?.includes(key) && stage.mapping[field as MappingKey])
      return `Conflicts with passing ${MAPPING.find((m) => m.key === field)?.label.toLowerCase()} as --${stage.mapping[field as MappingKey]} (advanced).`;
  }
  return '';
}

/** Why a field cannot be mapped in this stage ('' when it can): a manual option owns it, or
 * --cpus-per-task lacks one task per node. */
export function mappingBlock(field: MappingKey, rows: Row[]): string {
  const keys = rows.map((r) => r.key.trim());
  const owner = (CONFLICTS[field] ?? []).find((k) => keys.includes(k));
  if (owner) return `The option --${owner} sets this already.`;
  if (field === 'cpus-per-node') {
    const tasks = rows.find((r) => r.key.trim() === 'ntasks-per-node') ?? rows.find((r) => r.key.trim() === 'ntasks');
    if (tasks?.value.trim() !== '1') return 'Needs the option ntasks-per-node = 1.';
  }
  return '';
}

/** Every problem of the settings that the gateway would refuse; empty when they can be saved. */
export function problems(settings: Settings, rows: { sbatch: Row[]; srun: Row[] }): string[] {
  const out: string[] = [];
  for (const stage of ['sbatch', 'srun'] as const) {
    for (const row of rows[stage]) {
      const problem = rowProblem(row, settings[stage]);
      if (problem) out.push(`${stage} --${row.key || '?'}: ${problem}`);
    }
    // The rows above name their conflicts with a mapping; what is left is one task per node.
    const block = settings[stage].mapping['cpus-per-node'] ? mappingBlock('cpus-per-node', rows[stage]) : '';
    if (block) out.push(`${stage}: CPUs as --cpus-per-task. ${block}`);
  }
  if (
    settings.jobs &&
    !settings.sbatch.account &&
    !settings.srun.account &&
    !rows.sbatch.some((r) => r.key.trim()) &&
    !rows.srun.some((r) => r.key.trim())
  )
    out.push('Slurm jobs need at least one sbatch setting, for example a time limit.');
  return out;
}

// ------------------------------------------------------------------------------- time

/** Minutes of a Slurm time limit (`MM`, `MM:SS`, `HH:MM:SS`, `D-HH`, `D-HH:MM`, `D-HH:MM:SS`). */
export function parseTime(text: string): number | null {
  const m = /^(?:(\d+)-)?(\d+)(?::(\d{1,2}))?(?::(\d{1,2}))?$/.exec(text.trim());
  if (!m) return null;
  const [, d, a, b, c] = m;
  if (d !== undefined) {
    // D-HH, D-HH:MM, D-HH:MM:SS
    return Number(d) * 1440 + Number(a) * 60 + Number(b ?? 0) + (c ? Math.round(Number(c) / 60) : 0);
  }
  if (c !== undefined) return Number(a) * 60 + Number(b) + Math.round(Number(c) / 60);
  return Number(a) + (b ? Math.round(Number(b) / 60) : 0);
}

/** Slurm's spelling of `minutes`: `HH:MM:SS`, with `D-` from one day on. */
export function formatTime(minutes: number): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const rest = `${pad(hours)}:${pad(minutes % 60)}:00`;
  return days ? `${days}-${rest}` : rest;
}

/** "1 h 30 min", "2 days 4 h". */
export function timeWords(minutes: number): string {
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  const parts = [days ? `${days} day${days === 1 ? '' : 's'}` : '', hours ? `${hours} h` : '', mins ? `${mins} min` : ''];
  return parts.filter(Boolean).join(' ') || '0 min';
}

// ------------------------------------------------------------------------------- memory

const UNIT: Record<string, number> = { K: 1 / 1024, M: 1, G: 1024, T: 1024 * 1024 };

/** MiB of a Slurm memory value (`378000M`, `384G`, `384GiB`, a bare number in MiB). */
export function parseMemory(text: string): number | null {
  const m = /^(\d+)\s*(?:([KMGTkmgt])(?:i?B)?)?$/.exec(text.trim());
  if (!m) return null;
  return Math.round(Number(m[1]) * UNIT[(m[2] ?? 'M').toUpperCase()]);
}

/** "370 GiB", "512 MiB". */
export function memoryWords(mib: number): string {
  if (mib >= 1024 * 1024) return `${(mib / 1024 / 1024).toFixed(1).replace(/\.0$/, '')} TiB`;
  if (mib >= 1024) return `${Math.round(mib / 1024)} GiB`;
  return `${mib} MiB`;
}

// ------------------------------------------------------------------------------- jobs and refusals

/** The words for a job's state, and whether it is a warning. */
export function jobState(job: Job, now: number): { text: string; tone: 'wait' | 'run' | 'warn' | 'end' } {
  const since = (iso: string | null | undefined) => {
    if (!iso) return '';
    const minutes = Math.max(0, Math.round((now - Date.parse(iso)) / 60_000));
    return minutes < 1 ? ' · just now' : ` · ${timeWords(minutes)}`;
  };
  switch (job.state) {
    case 'submitting':
      return { text: 'submitting', tone: 'wait' };
    case 'pending':
      return { text: `waiting in the queue${since(job.created)}`, tone: 'wait' };
    case 'starting':
      return { text: 'starting its container', tone: 'wait' };
    case 'ready':
      return { text: `running${since(job.ready)}`, tone: 'run' };
    case 'stopping':
      return { text: 'cancelling', tone: 'wait' };
    case 'submission_unknown':
      return { text: 'submission unknown', tone: 'warn' };
    case 'terminal':
      return { text: `ended${job.reason ? ` (${job.reason.replace(/^scheduler_/, '').replace(/_/g, ' ')})` : ''}`, tone: 'end' };
    default:
      return { text: job.state, tone: 'wait' };
  }
}

export const UNKNOWN_TEXT =
  'The gateway sent the job to Slurm but never heard back, so nobody knows whether it runs. It keeps its slot and is not sent again. Opening the login lets the gateway look for it; until then it cannot be cancelled.';

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** The colour of a task's jobs: one hue per task, the same everywhere. */
export const taskColour = (task: string) => (task ? `hsl(${hash(task) % 360} 62% 56%)` : 'var(--color-text-faint)');

/** A refusal of the API: its text, and the what-if field it is about ('' for none). */
export function refusal(error: unknown): { message: string; field: string } {
  const text = error instanceof Error ? error.message : String(error ?? '');
  try {
    const parsed = JSON.parse(text) as { message?: string; field?: string };
    if (parsed && typeof parsed === 'object' && parsed.message) return { message: parsed.message, field: parsed.field ?? '' };
  } catch {
    // plain text
  }
  return { message: text, field: '' };
}

/** The what-if request without empty values (the gateway's defaults apply there). */
export function cleanRequest(request: Request): Request {
  return Object.fromEntries(Object.entries(request).filter(([, v]) => v !== null && v !== undefined && v !== '')) as Request;
}
