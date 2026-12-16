/**
 * Requests of agents holding `bridges.spawn` (PLAN.md 7.2): open, create or delete a bridge, or manage a machine's. Each
 * waits for the user; the store holds the current project's, loaded again on `bridges.requests`.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';

export type BridgeRequest = Schemas['BridgeRequest'];

const path = (id: string) => ({ params: { path: { request_id: id } } });

export const bridgeRequestsApi = {
  list: (project: string) => unwrap(api.GET('/api/bridge/requests', { params: { query: { project } } })),
  /** `factor`: passed once to the gateway's login, never stored. */
  approve: (id: string, factor?: string) =>
    unwrap(api.POST('/api/bridge/requests/{request_id}/approve', { ...path(id), body: factor ? { factor } : {} })),
  reject: (id: string) => unwrap(api.POST('/api/bridge/requests/{request_id}/reject', path(id))),
};

interface BridgeRequestsState {
  project: string | null;
  requests: BridgeRequest[];
  loaded: boolean;
  load(): Promise<void>;
}

export const useBridgeRequests = create<BridgeRequestsState>((set) => ({
  project: null,
  requests: [],
  loaded: false,
  async load() {
    const project = useDashboard.getState().projectId;
    if (!project) {
      set({ project: null, requests: [], loaded: true });
      return;
    }
    const requests = await bridgeRequestsApi.list(project);
    if (useDashboard.getState().projectId !== project) return; // switched meanwhile
    set({ project, requests, loaded: true });
  },
}));

export const pendingRequests = (requests: BridgeRequest[]) => requests.filter((r) => r.state === 'pending');

let wired = false;
/** Reload on `bridges.requests` of the current project, and when the project changes. */
export function wireBridgeRequests(): void {
  if (wired) return;
  wired = true;
  const reload = () => void useBridgeRequests.getState().load().catch(() => undefined);
  onEvent('bridges.requests', (event) => {
    const project = (event.data as { project?: string } | null)?.project;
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
