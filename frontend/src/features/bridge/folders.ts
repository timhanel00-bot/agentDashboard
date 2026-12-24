/**
 * Folders of Slurm clusters for agents: what they ask for (`folders.request`) and what they have.
 * The store holds the current project's waiting requests, loaded again on `folders.requests`; an
 * agent that holds `folders.approve` may decide before the user does.
 */
import { create } from 'zustand';
import { api, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';
import { confirmAction } from '../../ui';

export type FolderRequest = Schemas['FolderRequest'];
export type Folder = Schemas['Folder'];
export type NewFolder = Schemas['NewFolder'];
export type FolderAccess = Folder['access'];

export const ACCESS: Record<FolderAccess, string> = { ro: 'read only', rw: 'read and write' };

const path = (id: string) => ({ params: { path: { request_id: id } } });

interface FolderRequestsState {
  requests: FolderRequest[];
  loaded: boolean;
  load(): Promise<void>;
}

export const useFolderRequests = create<FolderRequestsState>((set) => ({
  requests: [],
  loaded: false,
  async load() {
    const project = useDashboard.getState().projectId;
    if (!project) {
      set({ requests: [], loaded: true });
      return;
    }
    const requests = await unwrap(api.GET('/api/compute/folders/requests', { params: { query: { project } } }));
    if (useDashboard.getState().projectId !== project) return; // switched meanwhile
    set({ requests, loaded: true });
  },
}));

let wired = false;
/** Reload on `folders.requests` of the current project, and when the project changes. */
export function wireFolderRequests(): void {
  if (wired) return;
  wired = true;
  const reload = () => void useFolderRequests.getState().load().catch(() => undefined);
  onEvent('folders.requests', (event) => {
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

/** A symbolic link gave another folder than the one named: keep it, or take it back at once. */
async function checkLink(asked: string, given: string, folder: string, agent: string): Promise<void> {
  if (!given || given === asked) return;
  const keep = await confirmAction({
    title: 'This folder leads somewhere else',
    body: `On the cluster ${asked} is a link to ${given}, so ${agent} now has ${given}. Keep that, or take it back?`,
    confirmLabel: 'Keep it',
    cancelLabel: 'Take it back',
  });
  if (!keep) await revokeFolder(folder);
}

export async function approveFolder(request: FolderRequest, access: FolderAccess): Promise<void> {
  const done = await unwrap(api.POST('/api/compute/folders/requests/{request_id}/approve', { ...path(request.id), body: { access } }));
  await checkLink(request.path, done.approved_path ?? '', done.grant ?? '', request.agent_name || 'the agent');
}

export async function denyFolder(id: string): Promise<void> {
  await unwrap(api.POST('/api/compute/folders/requests/{request_id}/deny', { ...path(id), body: {} }));
}

/** Give an agent a folder it did not ask for. */
export async function shareFolder(body: NewFolder): Promise<void> {
  const made = await unwrap(api.POST('/api/compute/folders', { body }));
  await checkLink(body.path, made.path, made.id, made.agent_name || 'the agent');
}

/** Take a folder back; the number of jobs that keep it until they end. */
export async function revokeFolder(id: string): Promise<number> {
  const done = await unwrap(api.POST('/api/compute/folders/{folder_id}/revoke', { params: { path: { folder_id: id } } }));
  return done.running ?? 0;
}
