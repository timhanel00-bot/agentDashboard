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

/** What helps when a connect error says that the host has no Apptainer; null for other errors.
 * computeMCP names the host since it looks for Apptainer's module itself; an older one does not. */
export function runtimeHint(error: string): string | null {
  const at = /apptainer not found(\s+on\s+\S)?/i.exec(error);
  if (!at) return null;
  const lines = 'If Apptainer has to be loaded or added to the PATH first, put the command into the setup lines of the machine.';
  return at[1] ? lines : `${lines} A newer computeMCP finds Apptainer modules by itself: updating it may be enough.`;
}
