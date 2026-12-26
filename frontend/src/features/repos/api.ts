/** Repos (PLAN.md 11.10): API calls, a small store and the `repos.changed` wiring. */
import { useEffect } from 'react';
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';
import { useAttention } from '../attention/store';
import type { ChangeRequest, ForgeRepoRequest, PublishBody, PublishRequest, Repo, RepoCreate, RepoPatch, RepoShareCreate } from './types';

const repo = (id: string) => ({ params: { path: { repo_id: id } } });
const request = (id: string) => ({ params: { path: { request_id: id } } });

export const reposApi = {
  list: (project: string) => unwrap(api.GET('/api/repos', { params: { query: { project } } })),
  create: (body: RepoCreate) => unwrap(api.POST('/api/repos', { body })),
  update: (id: string, body: RepoPatch) => unwrap(api.PATCH('/api/repos/{repo_id}', { ...repo(id), body })),
  remove: (id: string) => unwrap(api.DELETE('/api/repos/{repo_id}', repo(id))),
  branches: (id: string) => unwrap(api.GET('/api/repos/{repo_id}/branches', repo(id))),
  fetch: (id: string) => unwrap(api.POST('/api/repos/{repo_id}/fetch', repo(id))),
  publish: (id: string, body: PublishBody) => unwrap(api.POST('/api/repos/{repo_id}/publish', { ...repo(id), body })),
  share: (id: string, body: RepoShareCreate) => unwrap(api.POST('/api/repos/{repo_id}/shares', { ...repo(id), body })),
  unshare: (shareId: string) =>
    unwrap(api.DELETE('/api/repos/shares/{share_id}', { params: { path: { share_id: shareId } } })),
  requests: (project: string) => unwrap(api.GET('/api/repos/requests', { params: { query: { project } } })),
  approve: (id: string, scope: 'once' | 'route' = 'once') =>
    unwrap(api.POST('/api/repos/requests/{request_id}/approve', { params: { path: { request_id: id }, query: { scope } } })),
  changes: (project: string) => unwrap(api.GET('/api/repos/changes', { params: { query: { project } } })),
  approveChange: (id: string) => unwrap(api.POST('/api/repos/changes/{request_id}/approve', request(id))),
  rejectChange: (id: string) => unwrap(api.POST('/api/repos/changes/{request_id}/reject', request(id))),
  reject: (id: string) => unwrap(api.POST('/api/repos/requests/{request_id}/reject', request(id))),
  forgeRequests: (project: string) =>
    unwrap(api.GET('/api/repos/forge-requests', { params: { query: { project } } })),
  approveForge: (id: string) => unwrap(api.POST('/api/repos/forge-requests/{request_id}/approve', request(id))),
  rejectForge: (id: string) => unwrap(api.POST('/api/repos/forge-requests/{request_id}/reject', request(id))),
};

interface ProjectRepos {
  repos: Repo[];
  requests: PublishRequest[];
  changes: ChangeRequest[];
  forge: ForgeRepoRequest[];
}

interface ReposState extends ProjectRepos {
  project: string | null;
  /** Other projects with an attention item on the screen. */
  others: Record<string, ProjectRepos>;
  loaded: boolean;
  error: unknown;
  /** Bumped on every load, so open branch lists reload too. */
  version: number;
  load(): Promise<void>;
  loadOther(project: string): Promise<void>;
}

async function loadProject(project: string): Promise<ProjectRepos> {
  const [repos, requests, changes, forge] = await Promise.all([
    reposApi.list(project),
    reposApi.requests(project),
    reposApi.changes(project),
    reposApi.forgeRequests(project),
  ]);
  return { repos, requests, changes, forge };
}

export const useRepos = create<ReposState>((set) => ({
  project: null,
  others: {},
  repos: [],
  requests: [],
  changes: [],
  forge: [],
  loaded: false,
  error: null,
  version: 0,
  async load() {
    const project = useDashboard.getState().projectId;
    if (!project) {
      set({ project: null, repos: [], requests: [], changes: [], forge: [], loaded: true, error: null });
      return;
    }
    try {
      const found = await loadProject(project);
      if (useDashboard.getState().projectId !== project) return; // switched meanwhile
      set((s) => ({ project, ...found, loaded: true, error: null, version: s.version + 1 }));
    } catch (error) {
      set({ loaded: true, error });
    }
  },
  async loadOther(project) {
    try {
      const found = await loadProject(project);
      set((s) => ({ others: { ...s.others, [project]: found } }));
    } catch {
      /* the item keeps its summary; the next event tries again */
    }
  },
}));

export function findRepo(s: ReposState, id: string): Repo | undefined {
  return [s, ...Object.values(s.others)].flatMap((p) => p.repos).find((r) => r.id === id);
}

/** The pending request behind an attention item, of whichever project. */
export function useItemRequest<K extends 'requests' | 'changes' | 'forge'>(kind: K, itemId: string): ProjectRepos[K][number] | undefined {
  const project = useAttention((s) => s.items[itemId]?.project);
  const current = useDashboard((s) => s.projectId);
  const other = project && project !== current ? project : null;
  const loaded = useRepos((s) => (other ? other in s.others : s.loaded));
  useEffect(() => {
    wireReposEvents();
    if (loaded) return;
    void (other ? useRepos.getState().loadOther(other) : useRepos.getState().load());
  }, [loaded, other]);
  return useRepos((s) => {
    const list: ProjectRepos[K][number][] = (other ? s.others[other] : s)?.[kind] ?? [];
    return list.find((r) => r.status === 'pending' && r.attention === itemId);
  });
}

/** Run an action, then reload the list (the event would do it too, but not in every case). */
export async function andReload<T>(fn: () => Promise<T>): Promise<T> {
  const result = await fn();
  const { load, loadOther, others } = useRepos.getState();
  void load();
  for (const project of Object.keys(others)) void loadOther(project);
  return result;
}

function eventProject(data: unknown): string | null {
  if (typeof data === 'string') return data;
  if (data && typeof data === 'object') {
    const d = data as { project?: unknown; project_id?: unknown };
    if (typeof d.project === 'string') return d.project;
    if (typeof d.project_id === 'string') return d.project_id;
  }
  return null;
}

let wired = false;
/** Reload on `repos.changed` of the current project, and when the project changes. */
export function wireReposEvents() {
  if (wired) return;
  wired = true;
  const reload = () => void useRepos.getState().load();
  onEvent('repos.changed', (event) => {
    const project = eventProject(event.data);
    if (!project || project === useDashboard.getState().projectId) reload();
    const { others, loadOther } = useRepos.getState();
    if (project && project in others) void loadOther(project);
  });
  let project = useDashboard.getState().projectId;
  useDashboard.subscribe((s) => {
    if (s.projectId !== project) {
      project = s.projectId;
      reload();
    }
  });
}

/** The levels an agent sees: its own group, every group above it, then the top level (null). */
export function levelsOf(node: GraphNode, nodes: Record<string, GraphNode>): (string | null)[] {
  const out: (string | null)[] = [];
  let parent = node.kind === 'group' ? node.id : node.parent;
  const seen = new Set<string>();
  while (parent && !seen.has(parent)) {
    seen.add(parent);
    out.push(parent);
    parent = nodes[parent]?.parent ?? null;
  }
  out.push(null);
  return out;
}

/** Default publish target: the branch name without the `agents/<slug>/` prefix. */
export function defaultTarget(branch: string): string {
  return branch.replace(/^(refs\/heads\/)?agents\/[^/]+\//, '');
}
