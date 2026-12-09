/**
 * Typed REST client over the generated OpenAPI types.
 *
 *   import { api, unwrap } from '../../api/client';
 *   const node = await unwrap(api.POST('/api/nodes', { body: { kind: 'group', name: 'g' } }));
 *   await unwrap(api.POST('/api/agents/{agent_id}/start', { params: { path: { agent_id: id } } }));
 *
 * `unwrap` returns the data or throws an ApiError carrying the backend's `detail`.
 */
import createClient from 'openapi-fetch';
import type { paths } from './schema';

export const api = createClient<paths>({
  baseUrl: typeof window !== 'undefined' ? window.location.origin : '',
  // Late-bound so tests can stub globalThis.fetch.
  fetch: (request: Request) => globalThis.fetch(request),
});

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

interface FetchResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

function detailOf(error: unknown): string {
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail: unknown }).detail;
    return typeof detail === 'string' ? detail : JSON.stringify(detail);
  }
  return error ? String(error) : 'request failed';
}

export async function unwrap<T>(request: Promise<FetchResult<T>>): Promise<T> {
  const { data, error, response } = await request;
  if (!response.ok) throw new ApiError(response.status, detailOf(error));
  return data as T;
}
