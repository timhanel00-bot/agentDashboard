import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { AgentPalette } from './Palette';
import { BLANK_MIME, PRESET_MIME, usePresets } from './presets';

function stubFetch(presets: unknown, status = 200) {
  const fetch = vi.fn(async (req: Request) => {
    const path = new URL(req.url).pathname;
    if (path === '/api/presets') return new Response(JSON.stringify(presets), { status });
    if (path.endsWith('/instantiate'))
      return new Response(JSON.stringify({ id: 'n1', kind: 'agent', name: 'Reviewer' }), { status: 201 });
    return new Response('{}', { status: 404 });
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

function dataTransfer() {
  const data: Record<string, string> = {};
  return { data, setData: (k: string, v: string) => (data[k] = v), effectAllowed: '' };
}

describe('AgentPalette', () => {
  beforeEach(() => {
    usePresets.setState({ presets: [], available: false, loaded: false });
    useDashboard.setState({ nodes: {}, selectedId: null, projectId: 'p1', createAgent: { open: false, defaults: {} } });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('offers the blank agent when the presets endpoint is missing', async () => {
    stubFetch({ detail: 'Not Found' }, 404);
    await act(async () => {
      render(<AgentPalette />);
    });
    expect(screen.getByText('Blank agent')).toBeTruthy();
    expect(screen.getByText(/once the preset service is available/)).toBeTruthy();
    const dt = dataTransfer();
    fireEvent.dragStart(screen.getByText('Blank agent').closest('button')!, { dataTransfer: dt });
    expect(dt.data[BLANK_MIME]).toBe('blank');
    fireEvent.click(screen.getByText('Blank agent'));
    expect(useDashboard.getState().createAgent).toEqual({ open: true, defaults: { parent: null, position: { x: 0, y: 0 } } });
  });

  it('lists presets, drags them with the preset type, and instantiates on click', async () => {
    const fetch = stubFetch([{ id: 'reviewer', name: 'Reviewer', description: 'Reviews work', icon: 'clipboard-check', colour: '#0a0' }]);
    await act(async () => {
      render(<AgentPalette />);
    });
    const entry = (await screen.findByText('Reviewer')).closest('button')!;
    const dt = dataTransfer();
    fireEvent.dragStart(entry, { dataTransfer: dt });
    expect(dt.data[PRESET_MIME]).toBe('reviewer');
    await act(async () => {
      fireEvent.click(entry);
    });
    const post = fetch.mock.calls.map((c) => c[0] as Request).find((r) => r.method === 'POST')!;
    expect(new URL(post.url).pathname).toBe('/api/presets/reviewer/instantiate');
    expect(await post.json()).toEqual({ parent: null, position: { x: 0, y: 0 }, project: 'p1' });
    expect(useDashboard.getState().selectedId).toBe('n1');
  });

  it('opens the create dialog for a preset whose capabilities have options', async () => {
    const fetch = stubFetch([
      {
        id: 'ops', name: 'Ops', description: '', icon: 'bot', colour: 'green', instructions: ' Run the repos. ',
        capabilities: ['repos.manage'], skills: ['network-messaging', 'repo-control'], wake_interval_s: 0, wake_prompt: '',
        coordinator: false, manager: false, rank: 'mid', spawns: null, default_cli: true, runtime: null,
      },
    ]);
    await act(async () => {
      render(<AgentPalette />);
    });
    fireEvent.click((await screen.findByText('Ops')).closest('button')!);
    const { open, defaults } = useDashboard.getState().createAgent;
    expect(open).toBe(true);
    expect(defaults).toMatchObject({
      name: 'Ops', preset: 'ops', role_instructions: 'Run the repos.', capabilities: ['repos.manage'], skills: ['repo-control'],
    });
    expect(fetch.mock.calls.some((c) => (c[0] as Request).method === 'POST')).toBe(false);
  });
});
