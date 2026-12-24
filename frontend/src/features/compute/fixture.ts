/** A small topology for the tests: HAL with two environments, Rosi; a project with a group. */
import type { Schemas } from '../../api/types';
import type { Topology, Unit } from './derive';

const ref = (scope: string, kind: string, name: string) => ({ scope, kind, name, project: kind === 'project' ? '' : 'P' });
const line = (scope: ReturnType<typeof ref>, level: number, parent: string | null, state = '') => ({ scope, level, parent, state, runtime: '' });

export function unit(over: Partial<Unit> & { id: string }): Unit {
  return {
    name: over.id,
    parent: null,
    env: '',
    editable: false,
    can_have_environments: false,
    idle_stop: 0,
    second_factor: false,
    login: 'disconnected',
    server: `compute-${over.id.replace('.', '-')}`,
    host: 'hal',
    image: 'ubuntu:24.04',
    gpus: [],
    runtime: 'docker',
    configured: true,
    route: 'disconnected',
    error: '',
    cpus: null,
    memory: null,
    own: { cpus: null, memory: null, host_home: null, auto_connect: null, sandbox: null, build_location: null },
    offers: [],
    open: [],
    ...over,
  } as Unit;
}

export function mandate(over: Partial<Schemas['BridgeMandate']> = {}): Schemas['BridgeMandate'] {
  return {
    id: 'm1',
    agent: 't3',
    agent_name: 'three',
    project: 'p',
    machine: 'hal',
    machine_name: 'HAL',
    scope: 'project:p',
    scope_name: 'the project P',
    reason: '',
    request: 'r1',
    approved_at: '2026-12-11T09:00:00Z',
    state: 'active',
    ended_at: null,
    end_reason: '',
    own: {},
    access: [],
    needs_restart: [],
    actions: [],
    ...over,
  };
}

export function topology(): Topology {
  return {
    gateway: {
      available: true, detail: '', gateway: '', config: '', version: '0.2.0', kit: true, targets: [], ssh_config: '',
      container_key: '', setup_paths: [], environments: true, limits: true, can_update: false, source: '',
    },
    units: [
      unit({ id: 'hal', name: 'HAL', can_have_environments: true, route: 'connected' }),
      unit({ id: 'hal.rocm', name: 'ROCm', parent: 'hal', env: 'rocm', editable: true, route: 'connected',
        open: [{ agent: 't1', name: 'one', project: 'P', state: 'Open', active: true, by_mandate: false }] }),
      unit({ id: 'hal.cuda', name: 'CUDA', parent: 'hal', env: 'cuda', editable: true }),
      unit({ id: 'rosi', name: 'Rosi', host: 'rosi', second_factor: true }),
    ],
    scopes: [
      line(ref('dashboard', 'dashboard', 'Dashboard'), 0, null),
      line(ref('project:p', 'project', 'P'), 1, 'dashboard'),
      line(ref('node:g', 'group', 'G'), 2, 'project:p'),
      line(ref('node:t1', 'task', 'one'), 3, 'node:g', 'working'),
      line(ref('node:t2', 'task', 'two'), 3, 'node:g', 'idle'),
      line(ref('node:t3', 'task', 'three'), 2, 'project:p', 'idle'),
    ],
    jobs: [],
    job_kinds: [],
    mandates: [],
    folder_requests: [],
    folders: [],
    entries: [
      { unit: 'hal', scope: 'dashboard', offered: true },
      { unit: 'hal', scope: 'node:g', offered: false },
      { unit: 'hal.rocm', scope: 'project:p', offered: true },
      { unit: 'hal.cuda', scope: 'node:t3', offered: true },
    ],
  } as Topology;
}
