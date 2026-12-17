/** The Compute view's state: the topology, what is selected and hovered, and its API calls. */
import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { confirmed } from '../../app/confirmed';
import { noteUnits, useBridge } from '../bridge/store';
import type { Hover, Topology } from './derive';
import type { Job, Preview, Request, Settings, SlurmConfig } from './slurm';

export type Mode = 'map' | 'list';
export type Layers = 'rules' | 'live' | 'both';
export type NewEnvironment = Schemas['NewEnvironment'];
export type EnvironmentChange = Schemas['EnvironmentChange'];
export type GatewayConfig = Schemas['GatewayConfig'];
export type GatewayFileText = Schemas['GatewayFileText'];
export type GatewayFileEdit = Schemas['GatewayFileEdit'];
export type GatewayFileResult = Schemas['GatewayFileResult'];
export type SessionLimits = Schemas['SessionLimits-Output'];
export type JobPreset = Schemas['JobPreset'];
export type JobPresetIn = Schemas['JobPresetIn'];
export type ProfileOption = Schemas['ProfileOption'];

/** A job profile being written for a Slurm unit: from a dropped preset, or one it has. */
export interface ProfileDraft {
  unit: string;
  name: string;
  options: ProfileOption[];
  /** It replaces the unit's profile of this name (an edit), not a new one. */
  editing: boolean;
  /** Where it comes from, for the form's hint ("" for an edit). */
  from: string;
}

export type Selection =
  | { kind: 'unit'; id: string }
  /** `at`: the part of the settings to show first. */
  | { kind: 'machine'; id: string; at?: 'setup' }
  | { kind: 'task'; id: string }
  | { kind: 'scope'; id: string }
  | { kind: 'job'; id: string }
  /** The gateway's own settings and its files. */
  | { kind: 'gateway'; id: string }
  /** The form for a new machine, with the image dropped on "+ machine". */
  | { kind: 'add-machine'; id: string; image: string }
  /** A job preset of the library; id 'new' for a new one, `from` the preset it copies. */
  | { kind: 'job-preset'; id: string; from?: string };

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
  /** The height that form needs now. */
  formH: number;
  /** The gateway's files, as of the last load or change; null: not asked yet. */
  config: GatewayConfig | null;
  /** The file editor: which file it opens first, at which table, and lines to show next to the
   * text. */
  editor: { file: string; table: string; lines?: string[] } | null;
  /** A rack that refused an image: it shakes once more for every refusal. */
  shake: { machine: string; n: number } | null;
  /** The computeMCP update, wherever it was started. */
  update: UpdateState;
  /** The what-if request per unit: the preview shows it, "Start shared job" sends it. */
  whatIf: Record<string, Request>;
  /** The job preset library; null until loaded. */
  presets: JobPreset[] | null;
  /** The job profile form open in a unit's sheet. */
  draft: ProfileDraft | null;
  loadPresets(): Promise<void>;
  setDraft(draft: ProfileDraft | null): void;
  load(): Promise<void>;
  setMode(mode: Mode): void;
  setLayers(layers: Layers): void;
  select(selection: Selection | null): void;
  setHover(hover: Hover): void;
  toggle(scope: string, collapsed: boolean): void;
  openForm(machine: string, image: string): void;
  closeForm(): void;
  setFormH(height: number): void;
  loadConfig(): Promise<void>;
  openFile(file: string, table?: string, lines?: string[]): void;
  closeFile(): void;
  refuse(machine: string): void;
  runUpdate(): Promise<void>;
  setWhatIf(unit: string, request: Request): void;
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
  formH: 0,
  config: null,
  editor: null,
  shake: null,
  update: { phase: 'idle', since: 0, error: null },
  whatIf: {},
  presets: null,
  draft: null,
  async loadPresets() {
    set({ presets: await unwrap(api.GET('/api/compute/job-presets')) });
  },
  setDraft: (draft) => set({ draft }),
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
  closeForm: () => set({ form: null, formH: 0 }),
  setFormH(height) {
    if (get().formH !== height) set({ formH: height });
  },
  async loadConfig() {
    set({ config: await unwrap(api.GET('/api/compute/config')) });
  },
  openFile: (file, table = '', lines) => set({ editor: { file, table, lines } }),
  closeFile: () => set({ editor: null }),
  setWhatIf: (unit, request) => set((s) => ({ whatIf: { ...s.whatIf, [unit]: request } })),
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

// ------------------------------------------------------------------------------- limits, files

/** CPUs and memory of a machine's default container. */
export async function changeLimits(machine: string, body: Schemas['ContainerLimits']) {
  const result = await unwrap(api.PATCH('/api/bridges/{machine}/limits', { ...machinePath(machine), body }));
  bump();
  return result;
}

/** Look for Apptainer on the machine's host, up to a minute; setup lines are written when the
 * machine has none. */
export async function searchApptainer(machine: string) {
  try {
    return await unwrap(api.POST('/api/bridges/{machine}/apptainer', machinePath(machine)));
  } finally {
    bump();
  }
}

export function readFile(name: string): Promise<GatewayFileText> {
  return unwrap(api.GET('/api/compute/config/file', { params: { query: { name } } }));
}

export function checkFile(body: GatewayFileEdit): Promise<GatewayFileResult> {
  return unwrap(api.POST('/api/compute/config/check', { body }));
}

export async function saveFile(body: GatewayFileEdit): Promise<GatewayFileResult> {
  const result = await unwrap(api.PUT('/api/compute/config/file', { body }));
  if (result.saved) {
    void useCompute.getState().loadConfig().catch(() => undefined);
    bump();
  }
  return result;
}

export async function saveSessions(body: SessionLimits): Promise<void> {
  useCompute.setState({ config: await unwrap(api.PUT('/api/compute/config/sessions', { body })) });
}

/** Restart the gateway, after asking; false when the user declined. */
export async function restartGateway(): Promise<boolean> {
  const config = await confirmed('Restart the gateway?', 'Restart the gateway', (confirm) =>
    unwrap(api.POST('/api/compute/gateway/restart', { body: { confirm } })),
  );
  if (config) useCompute.setState({ config });
  bump();
  return config !== null;
}

// ------------------------------------------------------------------------------- Slurm

export function loadSlurm(machine: string): Promise<SlurmConfig> {
  return unwrap(api.GET('/api/bridges/{machine}/slurm', machinePath(machine)));
}

/** Write where the machine's containers run and its Slurm settings; the gateway reloads. Null
 * when the user did not agree to what moving the containers ends. */
export async function saveSlurm(machine: string, name: string, settings: Settings): Promise<SlurmConfig | null> {
  const title = settings.jobs ? `Run the containers of ${name} in Slurm jobs?` : `Run the containers of ${name} on its login host?`;
  const config = await confirmed(title, 'Move them', (confirm) =>
    unwrap(
      api.PUT('/api/bridges/{machine}/slurm', {
        params: { path: { machine }, query: { confirm } },
        body: settings,
      }),
    ),
  );
  bump();
  return config ?? null;
}

export function previewAllocation(id: string, request: Request): Promise<Preview> {
  return unwrap(api.POST('/api/bridges/{bridge_id}/preview', { ...unitPath(id), body: request }));
}

/** Log in to the cluster without starting a job. */
export async function openLogin(id: string, factor?: string) {
  const unit = await unwrap(api.POST('/api/bridges/{bridge_id}/login', { ...unitPath(id), body: { factor: factor || null } }));
  bump();
  return unit;
}

export async function startSharedJob(id: string, request: Request, factor?: string): Promise<{ job: Job | null; note: string }> {
  const result = await unwrap(api.POST('/api/bridges/{bridge_id}/shared', { ...unitPath(id), body: { request, factor: factor || null } }));
  bump();
  return { job: result.job ?? null, note: result.note ?? '' };
}

export async function cancelJob(id: string) {
  await unwrap(api.POST('/api/compute/jobs/{job_id}/cancel', { params: { path: { job_id: id } } }));
  bump();
}

// ------------------------------------------------------------------------------- job profiles

/** Save a preset of the library (id null: a new one) and load the library again. */
export async function saveJobPreset(id: string | null, body: JobPresetIn): Promise<JobPreset> {
  const preset = id
    ? await unwrap(api.PUT('/api/compute/job-presets/{preset_id}', { params: { path: { preset_id: id } }, body }))
    : await unwrap(api.POST('/api/compute/job-presets', { body }));
  await useCompute.getState().loadPresets();
  return preset;
}

export async function deleteJobPreset(id: string) {
  await unwrap(api.DELETE('/api/compute/job-presets/{preset_id}', { params: { path: { preset_id: id } } }));
  await useCompute.getState().loadPresets();
}

const profilePath = (id: string, name: string) => ({ params: { path: { bridge_id: id, name } } });

/** Write a job profile of a Slurm unit into its machine's file; the gateway reloads. */
export async function saveJobProfile(id: string, name: string, options: ProfileOption[]) {
  const unit = await unwrap(api.PUT('/api/bridges/{bridge_id}/job-profiles/{name}', { ...profilePath(id, name), body: { options } }));
  bump();
  return unit;
}

export async function removeJobProfile(id: string, name: string) {
  const unit = await unwrap(api.DELETE('/api/bridges/{bridge_id}/job-profiles/{name}', profilePath(id, name)));
  bump();
  return unit;
}
