/** Repos (PLAN.md 11.10): API calls, a small store and the `repos.changed` wiring. */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { GraphNode } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';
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

interface ReposState {
  project: string | null;
  repos: Repo[];
  requests: PublishRequest[];
  changes: ChangeRequest[];
  forge: ForgeRepoRequest[];
  loaded: boolean;
  error: unknown;
  /** Bumped on every load, so open branch lists reload too. */
  version: number;
  load(): Promise<void>;
}

export const useRepos = create<ReposState>((set) => ({
  project: null,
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
      const [repos, requests, changes, forge] = await Promise.all([
        reposApi.list(project),
        reposApi.requests(project),
        reposApi.changes(project),
        reposApi.forgeRequests(project),
      ]);
      if (useDashboard.getState().projectId !== project) return; // switched meanwhile
      set((s) => ({ project, repos, requests, changes, forge, loaded: true, error: null, version: s.version + 1 }));
    } catch (error) {
      set({ loaded: true, error });
    }
  },
}));

/** Run an action, then reload the list (the event would do it too, but not in every case). */
export async function andReload<T>(fn: () => Promise<T>): Promise<T> {
  const result = await fn();
  void useRepos.getState().load();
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
