/**
 * What the Map says in words: the state of a unit's container, why a machine takes no new
 * environment (and what helps), and whether a container is kept or fresh.
 */
import type { Gateway, Unit } from './derive';

/** "40 s", "12 min", "1 h 12 min", "2 d 3 h". */
export function duration(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 60) return `${s} s`;
  const min = Math.floor(s / 60);
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60);
  if (h < 24) return min % 60 ? `${h} h ${min % 60} min` : `${h} h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d} d ${h % 24} h` : `${d} d`;
}

/** The light of a unit: what its route does now. */
export function ledOf(unit: Unit): string {
  if (!unit.configured) return 'missing';
  if (unit.route === 'connected') return 'connected';
  if (unit.route === 'connecting') return 'connecting';
  if (unit.route === 'failed') return 'failed';
  if (unit.second_factor && unit.login === 'waiting') return 'waiting';
  return 'off';
}

/** The light and the words beside it. Whether a stopped container exists on the host is not
 * known here, so an unconnected unit is "stopped or not created yet". */
export function stateOf(unit: Unit, now: number): { led: string; text: string } {
  const led = ledOf(unit);
  const since = unit.connected_since ? Date.parse(unit.connected_since) : NaN;
  const text = {
    connected: `${unit.jobs ? 'logged in' : 'running'}${Number.isNaN(since) ? '' : ` · ${duration(now - since)}`}`,
    connecting: 'connecting',
    waiting: 'needs your code',
    failed: 'failed',
    off: unit.jobs ? 'not logged in' : 'stopped or not created yet',
    missing: 'not set up',
  }[led]!;
  return { led, text };
}

export type BlockKind = 'missing' | 'gateway' | 'update' | 'file';

export interface Block {
  kind: BlockKind;
  /** A few words, for the drop zone while an image is dragged. */
  short: string;
  /** The reason and what to do. */
  text: string;
}

/** Why a machine takes no new environment, or null when it does. */
export function blockOf(gateway: Gateway, machine: Unit | null, id: string): Block | null {
  if (!machine || !machine.configured) {
    return { kind: 'missing', short: 'not set up in the gateway', text: `The gateway has no machine ${id} any more.` };
  }
  if (!gateway.available) {
    return {
      kind: 'gateway',
      short: 'the gateway does not run',
      text: 'The computeMCP gateway on this computer does not run. Set it up or start it first (gateway card on the left).',
    };
  }
  if (!gateway.environments) {
    return {
      kind: 'update',
      short: 'needs the computeMCP update',
      text: 'The gateway runs an older computeMCP that knows no environments. Update it first.',
    };
  }
  if (!machine.can_have_environments) {
    return {
      kind: 'file',
      short: 'its configuration is edited by hand',
      text: machine.own_file
        ? `Its file systems/${id}.toml has no [container] and [bundle] table, which environments need. Add them there by hand.`
        : `Its configuration is not a file of its own (systems/${id}.toml), so the dashboard leaves it alone. Add [targets.${id}.environments.<name>] to the file that defines it, by hand.`,
    };
  }
  return null;
}

/** Whether the container is kept or fresh, in sentences. `host` is the machine's host. */
export function containerText(unit: Unit, host: string): string[] {
  if (!unit.configured) return [];
  const image = unit.image || 'its image';
  const where = host || 'the host';
  if (unit.jobs) return [`Jobs run in containers built from ${image}.`];
  const out: string[] = [];
  if (unit.runtime === 'docker') {
    out.push(
      'Kept between connections.',
      `It was created once from ${image}; what is installed in it stays until the container is removed on ${where}.`,
    );
    if (unit.home) out.push(`Its home directory is ${unit.home} on ${where} and is kept in any case.`);
  } else if (unit.runtime === 'apptainer') {
    out.push(`Built once from ${image} and reused.`);
  }
  return out;
}

/** A connect error that says the host has no Apptainer (computeMCP's helper scripts). */
const NO_APPTAINER = /apptainer not found/i;

const FOUND_AS: Record<string, string> = {
  path: 'on the PATH',
  folder: 'in a folder outside the PATH',
  module: 'as a module',
  spack: 'with Spack',
};

const STEPS: Record<string, string> = { path: 'the PATH and the usual folders', module: 'modules', spack: 'Spack' };

export interface Problem {
  what: string;
  why: string;
  todo?: string;
  lines?: string[];
}

/** The places that were gone through, in words; '' when the search did not get that far. */
function searchedWords(search: NonNullable<Unit['apptainer']>): string {
  const steps = (search.searched ?? []).map((s) => STEPS[s]);
  if (!steps.length) return '';
  const all = steps.length > 1 ? `${steps.slice(0, -1).join(', ')} and ${steps.at(-1)}` : steps[0];
  return `Searched on the host without success: ${all}${search.tried?.length ? ` (${search.tried.join(', ')})` : ''}.`;
}

/** Why Apptainer does not work on the machine, from the search on its host and the last connects
 * of its `units`; null when nothing is known to be wrong. */
export function apptainerProblem(machine: Unit, units: Unit[]): Problem | null {
  const search = machine.apptainer;
  const failed = units.some((u) => NO_APPTAINER.test(u.error ?? ''));
  if (!failed && (machine.runtime !== 'apptainer' || units.some((u) => u.route === 'connected'))) return null;
  if (search?.running) return null;
  const what = `Apptainer cannot start on ${machine.name}.`;
  const mine = (machine.setup_lines ?? []).length > 0;
  const lines = search?.written ? [] : (search?.lines ?? []);
  if (search?.source) {
    const found = `The dashboard found it on the host ${FOUND_AS[search.source]}`;
    if (lines.length && mine)
      return failed
        ? { what, why: `The setup lines in its file do not make it available. ${found}, with other lines; yours were left as they are.`, lines }
        : null;
    if (lines.length) return { what, why: `${found}, but could not save the setup lines: ${search.problem}`, lines };
    if (!failed) return null;
    return {
      what,
      why: `${found}${search.written ? ' and wrote the setup lines' : ''}, but the gateway does not find it there.`,
      todo: machine.jobs ? 'The compute nodes may be set up differently from the login node.' : undefined,
    };
  }
  if (!failed && (!search || mine)) return null;
  const ask =
    'Ask the site how Apptainer is made available (often a module) and put the commands into provision-env.' +
    (search?.docker && !search.slurm ? ' The host has Docker: runtime = "docker" in [container] works as well.' : '');
  if (!search) return { what, why: 'The gateway did not find it on the host.', todo: ask };
  const why = [searchedWords(search), search.problem].filter(Boolean).join(' ');
  if (failed || search.searched?.length) return { what, why, todo: ask };
  return { what: `It is not known whether Apptainer starts on ${machine.name}.`, why, todo: `${ask} If it is on the PATH, nothing is needed.` };
}

/** One quiet line about setup lines that the dashboard wrote; null when it wrote none. */
export function apptainerLine(machine: Unit): string | null {
  const search = machine.apptainer;
  if (!search?.written || !search.lines?.length) return null;
  const command = search.lines.at(-1)!.replace(/ >&2$/, '');
  return `Apptainer${search.version ? ` ${search.version}` : ''} found ${FOUND_AS[search.source ?? '']}: ${command}.`;
}

/** The module a set of setup lines loads Apptainer from; null when none does. */
export function loadedModule(lines: string[]): string | null {
  for (const line of lines) {
    const m = /^\s*module load (\S*apptainer\S*)\s*(?:>&2)?\s*$/.exec(line);
    if (m) return m[1];
  }
  return null;
}

/** The same lines with another version of that module. */
export function withModule(lines: string[], name: string): string[] {
  const now = loadedModule(lines);
  return now === null ? lines : lines.map((line) => (loadedModule([line]) === now ? `module load ${name} >&2` : line));
}
