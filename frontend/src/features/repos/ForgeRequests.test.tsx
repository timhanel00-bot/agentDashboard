import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useRepos } from './api';
import { ForgeRequestActions } from './ForgeRequests';
import type { ForgeRepoRequest } from './types';

const request = (id: string, more: Partial<ForgeRepoRequest>): ForgeRepoRequest => ({
  id, project_id: 'p', requested_by: 'a1', action: 'create', host: 'github.com', forge: 'github', account: 'me',
  path: 'me/tool', private: true, description: '', reason: '', before: null, status: 'pending', error: null, url: '',
  created_at: '2026-12-16T11:00:00Z', attention: `item-${id}`, decided_at: null, ...more,
});

describe('forge repository requests', () => {
  const calls: string[] = [];
  beforeEach(() => {
    calls.length = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        calls.push(`${req.method} ${new URL(req.url).pathname}`);
        return new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('approves the request of that very item', async () => {
    useRepos.setState({ loaded: true, forge: [request('x', { path: 'me/other' }), request('y', {})] });
    render(<ForgeRequestActions itemId="item-y" summary="raw" />);
    expect(screen.getByText('GitHub github.com, as me')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Create private me/tool' }));
    await waitFor(() => expect(calls).toContain('POST /api/repos/forge-requests/y/approve'));
  });

  it('says a delete cannot be undone, and rejects', async () => {
    useRepos.setState({ loaded: true, forge: [request('d', { action: 'delete', path: 'me/old' })] });
    render(<ForgeRequestActions itemId="item-d" summary="raw" />);
    expect(screen.getByText(/cannot be undone/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Reject' }));
    await waitFor(() => expect(calls).toContain('POST /api/repos/forge-requests/d/reject'));
  });
});
