/** Files feature (WP-E): types and calls of the embed API (PLAN.md 7.1, 8). */
import { api, ApiError, unwrap } from '../../api/client';
import type { Schemas } from '../../api/types';

export type Embed = Schemas['Embed'];
export type AgentEmbed = Schemas['AgentEmbed'];
export type EmbedCreate = Schemas['EmbedCreate'];
export type EmbedPreview = Schemas['EmbedPreview'];
export type Consequence = Schemas['Consequence'];
export type UploadInfo = Schemas['UploadInfo'];
export type FsListing = Schemas['FsListing'];
export type FsEntry = Schemas['FsEntry'];
export type FsLimits = Schemas['FsLimits'];
export type SourceKind = EmbedCreate['source_kind'];
export type EmbedMode = NonNullable<EmbedCreate['mode']>;

/** A file from a desktop drop with its path relative to the drop (`folder/sub/a.txt`). */
export interface DroppedFile {
  file: File;
  path: string;
}

export const listFs = (path?: string, hidden = false) =>
  unwrap(api.GET('/api/fs', { params: { query: { path: path ?? null, hidden } } }));

export const fsLimits = () => unwrap(api.GET('/api/fs/limits'));

export function listEmbeds(nodeId: string, kind: 'agent' | 'group'): Promise<(Embed | AgentEmbed)[]> {
  return kind === 'agent'
    ? unwrap(api.GET('/api/agents/{agent_id}/embeds', { params: { path: { agent_id: nodeId } } }))
    : unwrap(api.GET('/api/groups/{group_id}/embeds', { params: { path: { group_id: nodeId } } }));
}

export const previewEmbed = (target: string, body: Omit<EmbedCreate, 'confirm'>) =>
  unwrap(api.POST('/api/embeds/preview', { body: { target, ...body } }));

export function createEmbed(nodeId: string, kind: 'agent' | 'group', body: EmbedCreate): Promise<Embed> {
  return kind === 'agent'
    ? unwrap(api.POST('/api/agents/{agent_id}/embeds', { params: { path: { agent_id: nodeId } }, body }))
    : unwrap(api.POST('/api/groups/{group_id}/embeds', { params: { path: { group_id: nodeId } }, body }));
}

export async function removeEmbed(nodeId: string, kind: 'agent' | 'group', embedId: string, force = false) {
  if (kind === 'agent') {
    await unwrap(
      api.DELETE('/api/agents/{agent_id}/embeds/{embed_id}', {
        params: { path: { agent_id: nodeId, embed_id: embedId }, query: { force } },
      }),
    );
  } else {
    await unwrap(
      api.DELETE('/api/groups/{group_id}/embeds/{embed_id}', {
        params: { path: { group_id: nodeId, embed_id: embedId }, query: { force } },
      }),
    );
  }
}

export const retryEmbeds = (agentId: string) =>
  unwrap(api.POST('/api/agents/{agent_id}/embeds/retry', { params: { path: { agent_id: agentId } } }));

/** Multipart upload; openapi-fetch does not build FormData bodies, so this uses fetch directly. */
export async function uploadFiles(files: DroppedFile[]): Promise<UploadInfo[]> {
  const form = new FormData();
  for (const { file, path } of files) {
    form.append('paths', path);
    form.append('files', file, file.name);
  }
  const response = await globalThis.fetch(`${window.location.origin}/api/uploads`, {
    method: 'POST',
    body: form,
  });
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? (data as { detail: unknown }).detail : null;
    throw new ApiError(response.status, typeof detail === 'string' ? detail : `upload failed (${response.status})`);
  }
  return data as UploadInfo[];
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KiB', 'MiB', 'GiB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

export function patchEmbed(id: string, body: Schemas['EmbedPatch']) {
  return unwrap(api.PATCH('/api/embeds/{embed_id}', { params: { path: { embed_id: id } }, body }));
}
