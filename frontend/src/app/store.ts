/**
 * Client-side store (zustand). Core state: the network, runtimes, transcripts, selection, the
 * open view and the theme. It is fed by REST loads and by the single WebSocket.
 *
 * Features with their own state create their own zustand store in their folder and subscribe to
 * server events with `onEvent('message', handler)` or the `useServerEvent` hook; they do not
 * add fields here.
 */
import { useEffect, useRef } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../api/client';
import { connectEvents, type ConnectionState, type EventConnection, type ServerEvent } from '../api/events';
import { views, zoneOf } from './registry';
import type {
  Channel,
  Edge,
  GraphNode,
  Network,
  ForeignNode,
  Port,
  Project,
  QueueEntry,
  RuntimeInfo,
  TranscriptEntry,
} from '../api/types';

export type ViewParams = Record<string, string | undefined>;
export interface OpenView {
  id: string;
  params: ViewParams;
}
export type Theme = 'light' | 'dark';

export interface DashboardState {
  connection: ConnectionState;
  /** The dashboard projects (tabs), in tab order (PLAN.md 11.3). */
  projects: Project[];
  /** The project shown; null until the projects are loaded. */
  projectId: string | null;
  nodes: Record<string, GraphNode>;
  /** Ends in other projects of cross-project channels shown in this one. */
  foreign: Record<string, ForeignNode>;
  edges: Record<string, Edge>;
  channels: Record<string, Channel>;
  ports: Port[];
  /** Messages that went over each edge (edges without any are missing). */
  traffic: Record<string, number>;
  levels: Record<string, number>;
  runtimes: RuntimeInfo[];
  /** Transcripts of agents whose transcript was loaded (loadTranscript), by agent id. */
  transcripts: Record<string, TranscriptEntry[]>;
  queues: Record<string, QueueEntry[]>;
  selectedId: string | null;
  /** A tab the inspector should switch to (set by focusSettings, consumed by the inspector). */
  inspectorTab: string | null;
  /** The open area (PLAN.md 11.18), e.g. the Tasks board; null: the canvas. */
  area: OpenView | null;
  /** The open tool view, shown over the area. */
  view: OpenView | null;
  createAgent: { open: boolean; defaults: Record<string, unknown>; onCreated?: (node: GraphNode) => void };
  theme: Theme;

  setNetwork(network: Network): void;
  loadProjects(): Promise<void>;
  /** Switch to another project (tab): its own network, selection and views. */
  setProject(id: string): Promise<void>;
  loadNetwork(): Promise<void>;
  loadRuntimes(): Promise<void>;
  loadTranscript(agentId: string): Promise<void>;
  select(id: string | null): void;
  /** Select a node and show its Settings tab (e.g. to choose a missing runtime option). */
  focusSettings(id: string): void;
  /** Open a view where it belongs: an area replaces the area (and closes the tool), a tool opens
   * over the area. */
  openView(id: string, params?: ViewParams): void;
  /** Close the open tool (back to the area), else the area (back to the canvas). */
  closeView(): void;
  /** Switch the area (null: the canvas); an open tool closes. */
  openArea(id: string | null, params?: ViewParams): void;
  /** `onCreated` runs after the dialog created the agent (the Tasks board adds it to an item). */
  openCreateAgent(defaults?: Record<string, unknown>, onCreated?: (node: GraphNode) => void): void;
  closeCreateAgent(): void;
  setTheme(theme: Theme): void;
  applyEvent(event: ServerEvent): void;
}

function byId<T extends { id: string }>(items: T[]): Record<string, T> {
  return Object.fromEntries(items.map((i) => [i.id, i]));
}

function without<T>(record: Record<string, T>, id: string): Record<string, T> {
  const copy = { ...record };
  delete copy[id];
  return copy;
}

function initialTheme(): Theme {
  const saved = typeof localStorage !== 'undefined' ? localStorage.getItem('ad-theme') : null;
  if (saved === 'light' || saved === 'dark') return saved;
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches
    ? 'dark'
    : 'light';
}

const PROJECT_KEY = 'agentDashboard.project';

function savedProject(): string | null {
  try {
    return typeof localStorage !== 'undefined' ? localStorage.getItem(PROJECT_KEY) : null;
  } catch {
    return null;
  }
}

/** Whether a graph event belongs to the project shown. */
function inProject(s: DashboardState, kind: string, data: Record<string, unknown>): boolean {
  if (!s.projectId) return true;
  if (kind === 'node') return data.project === s.projectId || (data.id as string) in s.nodes;
  if (kind === 'channel')
    return data.project === s.projectId || data.peer_project === s.projectId || (data.id as string) in s.channels;
  return (data.channel as string) in s.channels || (data.id as string) in s.edges;
}

let refreshTimer: ReturnType<typeof setTimeout> | undefined;
/** Ports and levels are derived on the server; refetch shortly after structural changes. */
function scheduleNetworkRefresh() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => void useDashboard.getState().loadNetwork(), 150);
}

export const useDashboard = create<DashboardState>()((set, get) => ({
  connection: 'closed',
  projects: [],
  projectId: null,
  nodes: {},
  foreign: {},
  edges: {},
  channels: {},
  ports: [],
  traffic: {},
  levels: {},
  runtimes: [],
  transcripts: {},
  queues: {},
  selectedId: null,
  inspectorTab: null,
  area: null,
  view: null,
  createAgent: { open: false, defaults: {} },
  theme: initialTheme(),

  setNetwork(network) {
    set({
      nodes: byId(network.nodes),
      edges: byId(network.edges),
      channels: byId(network.channels),
      ports: network.ports,
      traffic: network.traffic ?? {},
      levels: network.levels,
      foreign: byId(network.foreign ?? []),
    });
  },
  async loadProjects() {
    const projects = await unwrap(api.GET('/api/projects'));
    const current = get().projectId ?? savedProject();
    const projectId = projects.some((p) => p.id === current) ? current : (projects[0]?.id ?? null);
    set({ projects, projectId });
  },
  async setProject(id) {
    // A project tab shows that project's canvas.
    if (id === get().projectId) {
      set({ area: null, view: null });
      return;
    }
    try {
      localStorage.setItem(PROJECT_KEY, id);
    } catch {
      /* private mode: the choice is not kept across reloads */
    }
    set({
      projectId: id,
      nodes: {},
      edges: {},
      channels: {},
      ports: [],
      traffic: {},
      levels: {},
      foreign: {},
      selectedId: null,
      area: null,
      view: null,
    });
    await get().loadNetwork();
  },
  async loadNetwork() {
    const project = get().projectId;
    const network = await unwrap(
      api.GET('/api/network', { params: { query: project ? { project } : {} } }),
    );
    if (get().projectId !== project) return; // switched meanwhile
    if (!project && network.project) set({ projectId: network.project });
    get().setNetwork(network);
  },
  async loadRuntimes() {
    set({ runtimes: await unwrap(api.GET('/api/runtimes')) });
  },
  async loadTranscript(agentId) {
    const rows = await unwrap(
      api.GET('/api/agents/{agent_id}/transcript', {
        params: { path: { agent_id: agentId }, query: { limit: 5000 } },
      }),
    );
    set((s) => {
      // Keep entries that arrived over the socket while loading.
      const live = (s.transcripts[agentId] ?? []).filter((e) => e.seq > (rows.at(-1)?.seq ?? 0));
      return { transcripts: { ...s.transcripts, [agentId]: [...rows, ...live] } };
    });
  },
  select(id) {
    set({ selectedId: id });
  },
  focusSettings(id) {
    set({ selectedId: id, inspectorTab: 'settings' });
  },
  openView(id, params = {}) {
    if (zoneOf(views.get(id)) === 'area') get().openArea(id, params);
    else set({ view: { id, params } });
  },
  closeView() {
    set((s) => (s.view ? { view: null } : { area: null }));
  },
  openArea(id, params = {}) {
    set({ area: id === null ? null : { id, params }, view: null });
  },
  openCreateAgent(defaults = {}, onCreated) {
    set({ createAgent: { open: true, defaults, onCreated } });
  },
  closeCreateAgent() {
    set({ createAgent: { open: false, defaults: {} } });
  },
  setTheme(theme) {
    localStorage.setItem('ad-theme', theme);
    set({ theme });
  },

  applyEvent(event) {
    const [kind, action] = event.type.split('.', 2);
    const data = event.data as Record<string, unknown>;
    if (kind === 'project') {
      set((s) => {
        if (action === 'deleted') {
          const projects = s.projects.filter((p) => p.id !== data.id);
          return { projects };
        }
        const project = data as unknown as Project;
        const others = s.projects.filter((p) => p.id !== project.id);
        return { projects: [...others, project].sort((a, b) => a.order - b.order) };
      });
      if (action === 'deleted' && get().projectId === data.id) {
        const next = get().projects[0];
        if (next) void get().setProject(next.id);
      }
      return;
    }
    if (kind === 'node' || kind === 'edge' || kind === 'channel') {
      if (!inProject(get(), kind, data)) {
        if (action === 'deleted') scheduleNetworkRefresh(); // a foreign end may have gone
        return;
      }
      const key = kind === 'node' ? 'nodes' : kind === 'edge' ? 'edges' : 'channels';
      set((s) => ({
        [key]:
          action === 'deleted'
            ? without(s[key] as Record<string, unknown>, data.id as string)
            : { ...s[key], [data.id as string]: data },
        selectedId: kind === 'node' && action === 'deleted' && s.selectedId === data.id ? null : s.selectedId,
      }));
      if (action !== 'updated' || kind !== 'node') scheduleNetworkRefresh();
      return;
    }
    if (event.type === 'traffic') {
      const { project, edges } = event.data as { project: string; edges: Record<string, number> };
      if (project === get().projectId) set((s) => ({ traffic: { ...s.traffic, ...edges } }));
      return;
    }
    if (event.type === 'session.event') {
      const entry = event.data as TranscriptEntry;
      set((s) => {
        const current = s.transcripts[entry.agent];
        if (!current) return {}; // not loaded: nobody is looking at this transcript
        if (current.length && current[current.length - 1].seq >= entry.seq) return {};
        return { transcripts: { ...s.transcripts, [entry.agent]: [...current, entry] } };
      });
      return;
    }
    if (event.type === 'session.queue') {
      const { agent, queue } = event.data as { agent: string; queue: QueueEntry[] };
      set((s) => ({ queues: { ...s.queues, [agent]: queue } }));
    }
  },
}));

// ---------------------------------------------------------------- server event subscriptions

type Listener = (event: ServerEvent) => void;
const listeners = new Set<{ prefix: string; fn: Listener }>();

function matches(prefix: string, type: string): boolean {
  return prefix === '*' || type === prefix || type.startsWith(prefix + '.');
}

/** Subscribe to server events by type prefix ('message', 'attention', 'skill.updated', '*'). */
export function onEvent(prefix: string, fn: Listener): () => void {
  const entry = { prefix, fn };
  listeners.add(entry);
  return () => listeners.delete(entry);
}

/** Hook form of onEvent; the handler may change between renders. */
export function useServerEvent(prefix: string, fn: Listener): void {
  const ref = useRef(fn);
  useEffect(() => {
    ref.current = fn;
  });
  useEffect(() => onEvent(prefix, (e) => ref.current(e)), [prefix]);
}

export function dispatchEvent(event: ServerEvent): void {
  useDashboard.getState().applyEvent(event);
  for (const { prefix, fn } of listeners) {
    if (matches(prefix, event.type)) {
      try {
        fn(event);
      } catch (err) {
        console.error('event listener failed', err);
      }
    }
  }
}

let connection: EventConnection | null = null;

/** Open the WebSocket once; on every (re)connect the network is reloaded. */
export function startEvents(): void {
  if (connection) return;
  connection = connectEvents(dispatchEvent, (state) => {
    useDashboard.setState({ connection: state });
    if (state === 'open') {
      const store = useDashboard.getState();
      void store
        .loadProjects()
        .then(() => store.loadNetwork())
        .catch(console.error);
    }
  });
}
