/** Sharing by level and bundles (PLAN.md 11.7): API calls, types and a small store. */
import { create } from 'zustand';
import { api, ApiError, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';
import { onEvent, useDashboard } from '../../app/store';

export type Share = Schemas['Share'];
export type EffectiveShare = Schemas['EffectiveShare'];
export type ShareCreate = Schemas['ShareCreate'];
export type SharePreview = Schemas['SharePreview'];
export type Bundle = Schemas['Bundle'];
export type BundleBody = Schemas['BundleBody'];
export type BundleEntry = Schemas['BundleEntry-Output'];
export type BundleApplyResult = Schemas['BundleApplyResult'];
export type Level = ShareCreate['level'];
export type ShareMode = NonNullable<ShareCreate['mode']>;
export type Consequence = Schemas['Consequence'];

/** Drag payload of a bundle from the palette. */
export const BUNDLE_MIME = 'application/x-agentdashboard-bundle';

export const LEVEL_LABEL: Record<Level, string> = {
  shared: 'every project',
  project: 'project',
  group: 'group',
  task: 'agent',
};

export const MODE_LABEL: Record<ShareMode, string> = {
  mirror: 'Link: live mirror (default)',
  mount: 'Link: container mount',
  copy: 'Copy: frozen snapshot',
};

export const sharingApi = {
  list: (project: string | null) =>
    unwrap(api.GET('/api/shares', { params: { query: { project: project ?? null } } })),
  effective: (nodeId: string) =>
    unwrap(api.GET('/api/shares/effective/{node_id}', { params: { path: { node_id: nodeId } } })),
  preview: (body: ShareCreate) => unwrap(api.POST('/api/shares/preview', { body })),
  create: (body: ShareCreate) => unwrap(api.POST('/api/shares', { body })),
  refresh: (id: string) =>
    unwrap(api.POST('/api/shares/{share_id}/refresh', { params: { path: { share_id: id } } })),
  setMode: (id: string, mode: ShareMode, confirm: string[] = []) =>
    unwrap(api.PATCH('/api/shares/{share_id}', { params: { path: { share_id: id } }, body: { mode, confirm } })),
  remove: (id: string) => unwrap(api.DELETE('/api/shares/{share_id}', { params: { path: { share_id: id } } })),
  bundles: () => unwrap(api.GET('/api/bundles')),
  createBundle: (body: BundleBody) => unwrap(api.POST('/api/bundles', { body })),
  saveBundle: (id: string, body: BundleBody) =>
    unwrap(api.PUT('/api/bundles/{bundle_id}', { params: { path: { bundle_id: id } }, body })),
  deleteBundle: (id: string) =>
    unwrap(api.DELETE('/api/bundles/{bundle_id}', { params: { path: { bundle_id: id } } })),
  applyBundle: (id: string, level: Level, target: string, confirm: string[] = []) =>
    unwrap(
      api.POST('/api/bundles/{bundle_id}/apply', {
        params: { path: { bundle_id: id } },
        body: { level, target, confirm },
      }),
    ),
};

/** The consequences a 409 answer asks the user to confirm, or null for other errors. */
export function consequencesOf(error: unknown): Consequence[] | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  try {
    const detail = JSON.parse(error.message) as { consequences?: Consequence[] };
    return Array.isArray(detail.consequences) ? detail.consequences : null;
  } catch {
    return null;
  }
}

/** A path typed or pasted by the user: `file://` URIs (file managers, uri-lists) become paths. */
export function normalizePath(raw: string): string {
  let text = raw.trim();
  const lines = text.split(/\r?\n/).filter((l) => l.trim() && !l.startsWith('#'));
  // Nautilus copies "x-special/nautilus-clipboard\ncopy\nfile:///…".
  const uri = lines.find((l) => l.startsWith('file://'));
  if (uri) text = uri;
  else if (lines.length) text = lines[lines.length - 1];
  if (text.startsWith('file://')) {
    try {
      text = decodeURIComponent(new URL(text).pathname);
    } catch {
      text = text.slice('file://'.length);
    }
  }
  if ((text.startsWith('"') && text.endsWith('"')) || (text.startsWith("'") && text.endsWith("'"))) {
    text = text.slice(1, -1);
  }
  return text.trim();
}

/** True for text that names a host path (dragged from a terminal or a uri-list). */
export function looksLikePath(raw: string): boolean {
  const p = normalizePath(raw);
  return (p.startsWith('/') || p.startsWith('~/')) && !p.includes('\n');
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KiB', 'MiB', 'GiB', 'TiB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

/** One line on how a share is realised, with the size when the fallback copied files. */
export function methodText(s: Share): string {
  if (s.status === 'failed') return s.detail || 'failed';
  if (s.mode === 'mount') return s.detail || 'read-only mount';
  if (s.mode === 'copy') return `frozen copy, ${s.files} file(s), ${formatBytes(s.bytes)}`;
  if (!s.method) return 'not built yet';
  const base = `${s.linked} file(s) hard-linked (no extra disk)`;
  if (!s.copied) return base;
  return `${base}; ${s.copied} copied, ${formatBytes(s.copied_bytes)} (${s.copy_reasons.join(', ')})`;
}

interface SharingState {
  shares: Share[];
  bundles: Bundle[];
  loaded: boolean;
  error: unknown;
  version: number;
  load(): Promise<void>;
}

export const useSharing = create<SharingState>((set) => ({
  shares: [],
  bundles: [],
  loaded: false,
  error: null,
  version: 0,
  async load() {
    try {
      const [shares, bundles] = await Promise.all([
        sharingApi.list(useDashboard.getState().projectId),
        sharingApi.bundles(),
      ]);
      set((s) => ({ shares, bundles, loaded: true, error: null, version: s.version + 1 }));
    } catch (error) {
      set({ loaded: true, error });
    }
  },
}));

let wired = false;
/** Reload on share and bundle events, and when the project changes. */
export function wireSharingEvents() {
  if (wired) return;
  wired = true;
  const reload = () => void useSharing.getState().load();
  onEvent('share', reload);
  onEvent('bundle', reload);
  onEvent('project', reload);
  let project = useDashboard.getState().projectId;
  useDashboard.subscribe((s) => {
    if (s.projectId !== project) {
      project = s.projectId;
      reload();
    }
  });
}
