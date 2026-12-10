import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Project } from '../api/types';
import { NO_OVERRIDES } from '../features/settings/SettingsFields';
import { ProjectTabs } from './ProjectTabs';
import { useDashboard } from './store';

const project = (id: string, name: string, order: number): Project =>
  ({
    id,
    name,
    order,
    runtime: null,
    runtime_binding: { target: null, mode: 'provisioned', status: 'none', detail: '' },
    created_at: '2026-01-01T00:00:00Z',
    effective_runtime: 'fake',
    agents: 1,
    nodes: 1,
  }) as Project;

function stubFetch() {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fetch = vi.fn(async (req: Request) => {
    const path = new URL(req.url).pathname;
    const body = req.method === 'GET' ? null : await req.json().catch(() => null);
    calls.push({ method: req.method, path, body });
    if (path === '/api/projects' && req.method === 'POST')
      return new Response(JSON.stringify(project('p3', 'new_project', 2)), { status: 201 });
    if (path === '/api/projects/p1' && req.method === 'PATCH')
      return new Response(JSON.stringify(project('p1', (body as { name: string }).name, 0)), { status: 200 });
    if (path === '/api/models') return Response.json({ vendors: [] });
    if (path === '/api/settings')
      return Response.json({ autocompact_tokens: 200000, unrestricted: false, agent_cli: 'claude', model: null, effort: null, bridge_targets: [] });
    if (path === '/api/network')
      return new Response(JSON.stringify({ nodes: [], edges: [], channels: [], foreign: [], project: 'p3' }), {
        status: 200,
      });
    return new Response('[]', { status: 200 });
  });
  vi.stubGlobal('fetch', fetch);
  return calls;
}

describe('ProjectTabs', () => {
  beforeEach(() => {
    localStorage.clear();
    useDashboard.setState({
      projects: [project('p1', 'empty_project', 0), project('p2', 'other', 1)],
      projectId: 'p1',
      nodes: {},
      view: null,
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('switches on click and renames the open tab in place', async () => {
    const calls = stubFetch();
    render(<ProjectTabs />);
    const tabs = screen.getAllByRole('tab');
    expect(tabs.map((t) => t.textContent)).toEqual(['empty_project', 'other']);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');

    fireEvent.click(tabs[0]);
    const input = screen.getByLabelText('project name') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'research' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });
    await waitFor(() => expect(screen.getAllByRole('tab')[0].textContent).toBe('research'));
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ name: 'research' });

    await act(async () => {
      fireEvent.click(screen.getByRole('tab', { name: 'other' }));
    });
    expect(useDashboard.getState().projectId).toBe('p2');
  });

  it('opens a new, blank project without asking for settings', async () => {
    const calls = stubFetch();
    render(<ProjectTabs />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    });
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ name: null, settings: NO_OVERRIDES });
    await waitFor(() => expect(useDashboard.getState().projectId).toBe('p3'));
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['empty_project', 'other', 'new_project']);
  });

  it('opens the project settings from the gear of the open tab', () => {
    stubFetch();
    render(<ProjectTabs />);
    fireEvent.click(screen.getByRole('button', { name: 'project settings' }));
    expect(useDashboard.getState().view).toEqual({ id: 'project-settings', params: { project: 'p1' } });
  });
});
