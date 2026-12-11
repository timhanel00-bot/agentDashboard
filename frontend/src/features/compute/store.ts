/** The Compute view's state: the topology, what is selected and hovered, and its API calls. */
import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { confirmed } from '../../app/confirmed';
import { noteUnits, useBridge } from '../bridge/store';
import type { Hover, Topology } from './derive';

export type Mode = 'map' | 'list';
export type Layers = 'rules' | 'live' | 'both';
export type NewEnvironment = Schemas['NewEnvironment'];
export type EnvironmentChange = Schemas['EnvironmentChange'];

export type Selection =
  | { kind: 'unit'; id: string }
  | { kind: 'machine'; id: string }
  | { kind: 'task'; id: string }
  | { kind: 'scope'; id: string }
  /** The form for a new machine, with the image dropped on "+ machine". */
  | { kind: 'add-machine'; id: string; image: string };

const MODE_KEY = 'ad-compute-mode';

function storedMode(): Mode {
  try {
    return localStorage.getItem(MODE_KEY) === 'list' ? 'list' : 'map';
  } catch {
    return 'map';
  }
}

interface ComputeStore {
  topology: Topology | null;
  error: unknown;
  mode: Mode;
  layers: Layers;
  selection: Selection | null;
  hover: Hover;
  collapsed: Record<string, boolean>;
  /** The inline form in a rack's "+ environment" slot: the machine and the image. */
  form: { machine: string; image: string } | null;
  /** A rack that refused an image: it shakes once more for every refusal. */
  shake: { machine: string; n: number } | null;
  /** The computeMCP update, wherever it was started. */
  update: UpdateState;
  load(): Promise<void>;
  setMode(mode: Mode): void;
  setLayers(layers: Layers): void;
  select(selection: Selection | null): void;
  setHover(hover: Hover): void;
  toggle(scope: string, collapsed: boolean): void;
  openForm(machine: string, image: string): void;
  closeForm(): void;
  refuse(machine: string): void;
  runUpdate(): Promise<void>;
}

export interface UpdateState {
  phase: 'idle' | 'running' | 'done' | 'failed';
  /** Date.now() when it started. */
  since: number;
  error: unknown;
}

let loading: Promise<void> | null = null;
let again = false;

export const useCompute = create<ComputeStore>()((set, get) => ({
  topology: null,
  error: null,
  mode: storedMode(),
  layers: 'both',
  selection: null,
  hover: null,
  collapsed: {},
  form: null,
  shake: null,
  update: { phase: 'idle', since: 0, error: null },
  async load() {
    // One request at a time; a change meanwhile loads once more afterwards.
    if (loading) {
      again = true;
      return loading;
    }
    loading = (async () => {
      try {
        do {
          again = false;
          const topology = await unwrap(api.GET('/api/compute/topology'));
          set({ topology, error: null });
          useBridge.setState({ targets: topology.gateway });
          noteUnits(topology.units.map((u) => u.id));
        } while (again);
      } catch (error) {
        set({ error });
      } finally {
        loading = null;
      }
    })();
    return loading;
  },
  setMode(mode) {
    try {
      localStorage.setItem(MODE_KEY, mode);
    } catch {
      // private mode: remembered for this page only
    }
    set({ mode });
  },
  setLayers: (layers) => set({ layers }),
  select: (selection) => set({ selection }),
  setHover(hover) {
    const now = get().hover;
    if (now?.kind !== hover?.kind || now?.id !== hover?.id) set({ hover });
  },
  toggle: (scope, collapsed) => set((s) => ({ collapsed: { ...s.collapsed, [scope]: collapsed } })),
  openForm: (machine, image) => set({ form: { machine, image } }),
  closeForm: () => set({ form: null }),
  refuse: (machine) => set((s) => ({ shake: { machine, n: (s.shake?.n ?? 0) + 1 } })),
  async runUpdate() {
    if (get().update.phase === 'running') return;
    set({ update: { phase: 'idle', since: 0, error: null } });
    try {
      // Running from the moment the user agreed: installing and restarting takes a while.
      const info = await updateGateway(() => set({ update: { phase: 'running', since: Date.now(), error: null } }));
      set({ update: { phase: info ? 'done' : 'idle', since: 0, error: null } });
      await get().load();
    } catch (error) {
      set({ update: { phase: 'failed', since: 0, error } });
    }
  },
}));

/** The time now, again every `ms` milliseconds (for "running · 12 min"). */
export function useNow(ms = 15_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(timer);
  }, [ms]);
  return now;
}

const bump = () => useBridge.setState((s) => ({ revision: s.revision + 1 }));

const machinePath = (machine: string) => ({ params: { path: { machine } } });
const unitPath = (id: string) => ({ params: { path: { bridge_id: id } } });

export async function addEnvironment(machine: string, body: NewEnvironment) {
  const unit = await unwrap(
    api.POST('/api/bridges/{machine}/environments', {
      ...machinePath(machine),
      body,
    }),
  );
  bump();
  return unit;
}

export async function changeEnvironment(id: string, body: EnvironmentChange) {
  const result = await unwrap(
    api.PATCH('/api/bridges/{bridge_id}/environment', {
      ...unitPath(id),
      body,
    }),
  );
  bump();
  return result;
}

/** One connection attempt; the factor goes to the gateway for this login only. */
export async function connectUnit(id: string, factor?: string) {
  const unit = await unwrap(
    api.POST('/api/bridges/{bridge_id}/connect', {
      ...unitPath(id),
      body: { factor: factor || null },
    }),
  );
  bump();
  return unit;
}

export async function stopUnit(id: string, name: string) {
  const done = await confirmed(`Stop the container of ${name}?`, 'Stop container', (confirm) =>
    unwrap(
      api.POST('/api/bridges/{bridge_id}/stop', {
        ...unitPath(id),
        body: { confirm },
      }),
    ),
  );
  bump();
  return done;
}

/** Install the tested computeMCP into the dashboard's gateway and restart it, after asking. */
export async function updateGateway(onStart?: () => void) {
  const info = await confirmed('Update computeMCP?', 'Update and restart', (confirm) => {
    if (confirm) onStart?.();
    return unwrap(api.POST('/api/bridge/update', { body: { confirm } }));
  });
  if (info) useBridge.setState({ targets: info });
  bump();
  return info;
}
