import { act, createEvent, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useDashboard } from '../../app/store';
import { AgentPalette } from './Palette';
import { BLANK_MIME, PRESET_MIME, usePresets } from './presets';

function stubFetch(presets: unknown, status = 200, projects: Record<string, unknown> = {}) {
  const fetch = vi.fn(async (req: Request) => {
    const path = new URL(req.url).pathname;
    const project = new URL(req.url).searchParams.get('project');
    if (path === '/api/presets') return Response.json(project ? projects[project] ?? [] : presets, { status });
    if (req.method === 'PUT') return new Response('{}');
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

  it('starts on General and shows only the active project’s presets in Project', async () => {
    const fetch = stubFetch([{ id: 'worker', name: 'Worker' }], 200, {
      p2: [{ id: 'p2:a', name: 'Analyst' }, { id: 'p2:b', name: 'Builder' }],
    });
    await act(async () => void render(<AgentPalette />));
    const general = screen.getByRole('tab', { name: 'General' });
    expect(general.getAttribute('aria-selected')).toBe('true');
    expect(screen.getByText('Worker')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'Project' }));
    expect(screen.getByText(/No project presets yet/)).toBeTruthy();
    expect(screen.queryByText('Worker')).toBeNull();
    expect(screen.queryByText('Blank agent')).toBeNull();
    await act(async () => useDashboard.setState({ projectId: 'p2' }));
    await act(async () => void fireEvent.keyDown(screen.getByText('Builder'), { key: 'ArrowUp', altKey: true }));
    const put = fetch.mock.calls.map(([r]) => r).find((r) => r.method === 'PUT')!;
    expect(new URL(put.url).search).toBe('?project=p2');
    expect(await put.json()).toEqual({ order: ['p2:b', 'p2:a'] });
    expect(usePresets.getState().order).toEqual(['worker', ':blank']);
    await act(async () => void fireEvent.click(screen.getByText('Analyst')));
    const post = fetch.mock.calls.map(([r]) => r).find((r) => r.method === 'POST')!;
    expect(await post.json()).toMatchObject({ project: 'p2' });
    await act(async () => useDashboard.setState({ projectId: 'p1' }));
    expect(screen.queryByText('Builder')).toBeNull();
    expect(screen.getByText(/No project presets yet/)).toBeTruthy();
    fireEvent.click(general);
    expect(screen.getByText('Worker')).toBeTruthy();
  });

  it('sorts its entries by drag and by keyboard, and saves the order', async () => {
    const fetch = stubFetch(['worker', 'reviewer'].map((id) => ({ id, name: id, description: '', icon: 'bot', colour: 'blue' })));
    await act(async () => {
      render(<AgentPalette />);
    });
    const shown = () => usePresets.getState().order;
    const entry = (name: string) => screen.getByText(name).closest<HTMLElement>('[role=listitem]')!;
    expect(shown()).toEqual(['worker', ':blank', 'reviewer']);
    const dt = { ...dataTransfer(), dropEffect: '' };
    fireEvent.dragStart(screen.getByText('reviewer').closest('button')!, { dataTransfer: dt });
    entry('worker').getBoundingClientRect = () => ({ top: 0, height: 40 }) as DOMRect;
    const over = createEvent.dragOver(entry('worker'), { dataTransfer: dt });
    Object.defineProperty(over, 'clientY', { value: 5 }); // jsdom's drag events have no position
    fireEvent(entry('worker'), over);
    expect(entry('worker').dataset.before).toBe('');
    await act(async () => {
      fireEvent.drop(entry('worker'), { dataTransfer: dt });
    });
    const put = fetch.mock.calls.map((c) => c[0] as Request).find((r) => r.method === 'PUT')!;
    expect(new URL(put.url).pathname).toBe('/api/preset-order');
    expect(await put.json()).toEqual({ order: ['reviewer', 'worker', ':blank'] });
    expect(entry('worker').dataset.before).toBeUndefined();
    await act(async () => {
      fireEvent.keyDown(screen.getByText('reviewer').closest('button')!, { key: 'ArrowDown', altKey: true });
    });
    expect(shown()).toEqual(['worker', 'reviewer', ':blank']);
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
