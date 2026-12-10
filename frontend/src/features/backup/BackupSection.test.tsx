import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BackupSection } from './BackupSection';

const backup = (id: string, sections: object) => ({
  path: `/state/backups/${id}.zip`,
  name: `${id}.zip`,
  size: 2048,
  created_at: '2026-01-02T03:04:05Z',
  kind: 'project',
  automatic: false,
  sections: { graph: true, chats: true, messages: false, workspaces: false, ...sections },
  projects: [{ id, name: id, agents: 1, exists: true }],
});

function stubFetch() {
  const posts: { path: string; body: unknown }[] = [];
  let job: object | null = null;
  vi.stubGlobal('fetch', vi.fn(async (req: Request) => {
    const path = new URL(req.url).pathname;
    if (req.method === 'POST') {
      const body = await req.json();
      posts.push({ path, body });
      if (path === '/api/backups/inspect') return Response.json(backup('p1', { workspaces: true }));
      const action = path.endsWith('import') ? 'import' : 'export';
      job = { id: 'j', action, project: 'p1', state: 'done', step: '', bytes: 0, path: '/x.zip', warnings: [], error: null, safety_backup: null };
      return Response.json({ ...job, state: 'running' }, { status: 202 });
    }
    if (path === '/api/backups/job') return Response.json(job);
    if (path === '/api/backups') return Response.json({ folder: '/state/backups', backups: [backup('p1', {}), backup('p2', {})] });
    return new Response('{}', { status: 404 });
  }));
  return posts;
}

describe('BackupSection', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('exports the graph and chats by default, the rest on request', async () => {
    const posts = stubFetch();
    await act(async () => {
      render(<BackupSection projectId="p1" />);
    });
    const checks = screen.getAllByRole('checkbox') as HTMLInputElement[];
    expect(checks.map((c) => c.checked)).toEqual([true, true, false, false]);
    fireEvent.click(checks[3]);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Export' }));
    });
    expect(posts).toEqual([
      {
        path: '/api/backups/export',
        body: { project: 'p1', folder: null, sections: { graph: true, chats: true, messages: false, workspaces: true } },
      },
    ]);
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('Saved to /x.zip'), { timeout: 3000 });
  });

  it('restores a backup of the project after a confirmation', async () => {
    const posts = stubFetch();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const reload = vi.fn();
    await act(async () => {
      render(<BackupSection projectId="p1" reload={reload} />);
    });
    const entries = screen.getAllByRole('button', { name: /^\d.*, p\d/ });
    expect(entries).toHaveLength(1); // not the one of the other project
    await act(async () => {
      fireEvent.click(entries[0]);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Restore' }));
    });
    expect(confirm.mock.calls[0][0]).toContain('Replaces in p1: graph, chats, workspaces');
    expect(posts.at(-1)).toEqual({
      path: '/api/backups/import',
      body: {
        path: '/state/backups/p1.zip',
        project: 'p1',
        sections: { graph: true, chats: true, messages: false, workspaces: true },
      },
    });
    await waitFor(() => expect(reload).toHaveBeenCalled(), { timeout: 3000 });
  });
});
