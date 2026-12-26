import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { AttentionRow } from '../attention/AttentionView';
import { AgentPrograms } from './AgentPrograms';
import { usePrograms, type Program } from './store';

const claude: Program = {
  provider: 'claude', name: 'Claude Code', latest: '2.2.0', current: '2.1.0', previous: '2.0.0',
  newer: true, discarded: false, state: 'idle', detail: '', attention: 'i1',
};
const item = {
  id: 'i1', agent: 'program:claude', kind: 'update', summary: 'Claude Code 2.2.0 is available.',
  created_at: '2026-12-26T12:00:00Z', resolved_at: null, project: '',
} as never;

function serve(answer: (path: string) => Program[]) {
  const sent: string[] = [];
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname;
    if (request.method === 'POST') sent.push(path);
    return Response.json(answer(path));
  });
  return sent;
}

afterEach(() => {
  vi.unstubAllGlobals();
  usePrograms.setState({ programs: null });
  useDashboard.setState({ runtimes: [] });
});

it('a new release is updated or discarded, not resolved', async () => {
  usePrograms.setState({ programs: [claude] });
  const sent = serve((path) => [{ ...claude, ...(path.endsWith('update') ? { state: 'running' as const, detail: 'installing Claude Code 2.2.0' } : {}) }]);
  render(<AttentionRow item={item} />);
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Update', 'Discard']);
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
  await waitFor(() => expect(sent).toEqual(['/api/runtimes/terok/programs/claude/discard']));
  await waitFor(() => expect((screen.getByRole('button', { name: 'Update' }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole('button', { name: 'Update' }));
  await screen.findByText('installing Claude Code 2.2.0');
  expect((screen.getByRole('button', { name: 'Updating…' }) as HTMLButtonElement).disabled).toBe(true);
});

it('settings show the versions and go back to the one before', async () => {
  useDashboard.setState({ runtimes: [{ name: 'terok', available: true }] as never });
  usePrograms.setState({ programs: [claude, { ...claude, provider: 'codex', name: 'Codex', current: null, previous: null, newer: false }] });
  const sent = serve(() => [{ ...claude, current: '2.0.0', previous: '2.1.0' }]);
  render(<AgentPrograms />);
  expect(screen.getByText(/agents use 2.1.0, newest is 2.2.0/)).toBeTruthy();
  expect(screen.getByText(/the version built into each container/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Switch to 2.0.0' }));
  await screen.findByText(/agents use 2.0.0/);
  expect(sent).toEqual(['/api/runtimes/terok/programs/claude/previous']);
});
