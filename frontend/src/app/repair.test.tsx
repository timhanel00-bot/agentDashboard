import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode } from '../api/types';
import { AttentionRow } from '../features/attention/AttentionView';
import { DashboardSettings } from '../features/dashboard-settings';
import { JobSheet } from '../features/compute/Jobs';
import type { Job } from '../features/compute/slurm';
import type { Model } from '../features/compute/derive';
import { useDashboard } from './store';

const agent = { id: 'a1', kind: 'agent', name: 'Worker', project: 'p1', agent_cli: 'claude', state: 'error' } as AgentNode;
const item = (kind: string, summary: string) =>
  ({ id: 'i1', agent: 'a1', kind, summary, created_at: '2026-12-24T18:00:00Z', resolved_at: null, project: 'p1' }) as never;

/** Answers by path; what was sent is in the returned list. */
function serve(answers: Record<string, unknown>) {
  const sent: { method: string; path: string; body: string }[] = [];
  vi.stubGlobal('fetch', async (request: Request) => {
    const path = new URL(request.url).pathname;
    sent.push({ method: request.method, path, body: await request.clone().text() });
    const body = answers[`${request.method} ${path}`];
    return body === undefined ? new Response(null, { status: 204 }) : Response.json(body);
  });
  return sent;
}

afterEach(() => {
  vi.unstubAllGlobals();
  useDashboard.setState({ nodes: {}, projects: [], runtimes: [] });
});

describe('repairs in a terminal', () => {
  it("offers terok's setup where a start failed on it", async () => {
    const sent = serve({});
    useDashboard.setState({ nodes: { a1: agent } });
    render(<AttentionRow item={item('error', 'start failed: SetupRequiredError. press Set up terok, or run `terok setup`')} />);
    fireEvent.click(screen.getByRole('button', { name: 'Set up terok' }));
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Terminal opened'));
    expect(sent.map((s) => `${s.method} ${s.path}`)).toEqual(['POST /api/runtimes/terok/setup']);
  });

  it("signs in to the agent's own provider", async () => {
    const sent = serve({});
    const project = { id: 'p1', runtime_binding: { status: 'ready', target: 'agentdash-p1' } };
    useDashboard.setState({ nodes: { a1: agent }, projects: [project] as never });
    render(<AttentionRow item={item('signin', 'The sign-in of claude has expired.')} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].path).toBe('/api/runtimes/terok/auth/claude');
    expect(JSON.parse(sent[0].body)).toEqual({ project_id: 'p1' });
  });
});

describe('dashboard settings', () => {
  it('start with the default provider and rebuild the images', async () => {
    const sent = serve({
      'GET /api/providers': [
        { id: 'codex', name: 'Codex' },
        { id: 'claude', name: 'Claude Code' },
      ],
      'GET /api/settings': { agent_cli: 'claude' },
      'GET /api/runtimes/terok/programs': [],
      'GET /api/runtimes/terok/containers': [
        { agent: 'a1', name: 'Worker', project: 'p1', running: true, image_from: '2026-12-17T10:00:00Z', outdated: true, marked: false },
      ],
      'GET /api/runtimes/terok/containers/a1/files': ['/home/dev/work'],
      'GET /api/runtimes/terok/update': { state: 'idle', detail: '', projects: [], moved: 0, finished_at: null },
      'POST /api/runtimes/terok/update': { state: 'running', detail: 'demo (1 of 2)', projects: [], moved: 0, finished_at: null },
    });
    useDashboard.setState({ runtimes: [{ name: 'terok', available: true }], projects: [{ id: 'p1', name: 'demo', settings: {}, runtime_binding: {} }] } as never);
    render(<DashboardSettings />);
    fireEvent.click(await screen.findByLabelText(/^Worker: .*there is a newer one/));
    await screen.findByText('Copied into its workspace first: /home/dev/work');
    const button = screen.getByRole('button', { name: 'Rebuild images, fresh container for 1' });
    // One provider menu only: the default of all agents. Sign-in has a line per provider.
    const menus = (await screen.findAllByLabelText('Provider')) as HTMLSelectElement[];
    expect(menus.map((menu) => menu.value)).toEqual(['claude']);
    fireEvent.click(await screen.findByText('Codex', { selector: 'summary' }));
    await screen.findByRole('button', { name: 'Sign in' });
    fireEvent.click(button);
    await screen.findByText('demo (1 of 2)');
    expect(JSON.parse(sent.find((s) => s.method === 'POST')!.body)).toEqual({ agents: ['a1'] });
  });
});

describe('a waiting job', () => {
  it("shows Slurm's reason, what to change, and when it may start", async () => {
    serve({
      'GET /api/compute/jobs/j1/why': {
        text: 'Slurm holds it back: PartitionConfig.',
        fix: 'Set the account acct-a.',
        reason: 'PartitionConfig',
        estimated_start: '2026-12-25T04:27:15Z',
      },
    });
    const job = { id: 'j1', unit: 'cluster-a', kind: 'shared', state: 'pending', request: {}, job_kind: '', reason: '', created: null } as unknown as Job;
    render(<JobSheet job={job} m={{ units: {}, colours: {} } as unknown as Model} />);
    const text = await screen.findByText(/PartitionConfig/);
    expect(text.textContent).toContain('Set the account acct-a.');
    expect(text.textContent).toContain('Slurm expects to start it');
  });
});
