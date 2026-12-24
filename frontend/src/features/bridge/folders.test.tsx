import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { ConfirmHost } from '../../ui';
import { model } from '../compute/derive';
import { Folders } from '../compute/Folders';
import { topology, unit } from '../compute/fixture';
import { FolderRequestActions } from './FolderRequests';
import { useFolderRequests, type Folder, type FolderRequest } from './folders';

const request = (over: Partial<FolderRequest> = {}): FolderRequest => ({
  id: 'dreq_1', project: 'p', agent: 't1', agent_name: 'one', unit: 'rosi', unit_name: 'Rosi', machine: 'rosi', client: 'c',
  path: '/project/a', access: 'rw', reason: 'The density input', state: 'pending', created_at: '2026-12-24T10:00:00Z',
  decided_at: null, decided_by: '', decided_by_name: '', note: '', approved_path: '', approved_access: null, handle: '', grant: '',
  attention: 'item', ...over,
});
const folder = (over: Partial<Folder> = {}): Folder => ({
  id: 'dgrant_1', handle: 'data_1', agent: 't1', agent_name: 'one', unit: 'rosi', unit_name: 'Rosi', machine: 'rosi',
  path: '/project/b', mount_path: '/project/b', access: 'ro', approved_at: null, approved_by: 'r', approved_by_name: 'R', ...over,
});

describe('folders of a cluster', () => {
  const calls: { path: string; body: string }[] = [];
  let answers: Record<string, { status?: number; body: unknown }> = {};
  beforeEach(() => {
    calls.length = 0;
    answers = {};
    useDashboard.setState({ projectId: 'p' });
    useFolderRequests.setState({ loaded: true, requests: [request()] });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const path = `${req.method} ${new URL(req.url).pathname}`;
        if (req.method === 'POST') calls.push({ path, body: await req.text() });
        const found = answers[path] ?? { body: req.method === 'GET' ? [] : request({ state: 'approved', approved_path: '/project/a' }) };
        return new Response(JSON.stringify(found.body), { status: found.status ?? 200, headers: { 'content-type': 'application/json' } });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('offers writing, only reading, and denying on the attention item', async () => {
    render(<FolderRequestActions itemId="item" />);
    expect(screen.getByRole('button', { name: 'Approve: read and write' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Read only' }));
    await waitFor(() => expect(calls).toEqual([{ path: 'POST /api/compute/folders/requests/dreq_1/approve', body: '{"access":"ro"}' }]));
    // Decided: the list came back without it.
    await waitFor(() => expect(screen.queryByRole('button')).toBeNull());
  });

  it('never offers writing for a request to read, and shows why the gateway refuses', async () => {
    useFolderRequests.setState({ requests: [request({ access: 'ro' })] });
    answers['POST /api/compute/folders/requests/dreq_1/approve'] = { status: 409, body: { detail: 'the login to Rosi is not open' } };
    answers['GET /api/compute/folders/requests'] = { body: [request({ access: 'ro' })] };
    render(<FolderRequestActions itemId="item" />);
    expect(screen.queryByRole('button', { name: /write/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Approve: read only' }));
    expect(await screen.findByText(/login to Rosi is not open/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Deny' })).toBeTruthy();
  });

  it('asks when the folder is a link, and takes it back when that was not meant', async () => {
    answers['POST /api/compute/folders/requests/dreq_1/approve'] = { body: request({ state: 'approved', approved_path: '/home/me', grant: 'dgrant_9' }) };
    answers['POST /api/compute/folders/dgrant_9/revoke'] = { body: { running: 0 } };
    render(
      <>
        <ConfirmHost />
        <FolderRequestActions itemId="item" />
      </>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Approve: read and write' }));
    expect(await screen.findByText(/is a link to \/home\/me/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Take it back' }));
    await waitFor(() => expect(calls.map((c) => c.path)).toContain('POST /api/compute/folders/dgrant_9/revoke'));
  });

  it('lists what waits and what is given on the machine, and gives a folder', async () => {
    const top = { ...topology(), folder_requests: [request()], folders: [folder()] };
    top.units = top.units.map((u) =>
      u.id === 'rosi' ? unit({ ...u, jobs: true, open: [{ agent: 't2', name: 'two', project: 'P', state: 'Open', active: true, by_mandate: false }] }) : u,
    );
    answers['GET /api/compute/topology'] = { body: top };
    answers['POST /api/compute/folders'] = { status: 201, body: folder({ path: '/scratch/x' }) };
    const { unmount } = render(<Folders m={model(top)} machine="rosi" />);
    expect(screen.getByRole('group', { name: 'one asks for /project/a' })).toBeTruthy();
    expect(screen.getByRole('group', { name: 'one has /project/b' }).textContent).toMatch(/approved by R/);
    const give = screen.getByRole('button', { name: 'Give', hidden: true }) as HTMLButtonElement;
    const path = screen.getByLabelText('Folder on the cluster');
    fireEvent.change(path, { target: { value: 'scratch/x' } });
    expect(give.disabled).toBe(true);
    fireEvent.change(path, { target: { value: '/scratch/x' } });
    fireEvent.click(give);
    await waitFor(() =>
      expect(calls).toEqual([{ path: 'POST /api/compute/folders', body: '{"agent":"t2","unit":"rosi","path":"/scratch/x","access":"ro"}' }]),
    );
    unmount();
    // A task shows its own, another one nothing.
    const { container } = render(<Folders m={model(top)} agent="t2" />);
    expect(container.textContent).toBe('');
  });
});
