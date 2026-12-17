import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode } from '../api/types';
import { registerCreateAgentSection, registerInspectorTab, registerNodeAction, registerView } from './registry';
import { Shell } from './Shell';
import { useDashboard } from './store';

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  close() {}
}

const agent: AgentNode = {
  id: 'a1',
  kind: 'agent',
  name: 'worker',
  parent: null,
  position: { x: 0, y: 0 },
  preset: null,
  project: 'p1',
  preset_applied: true,
  role_instructions: '',
  runtime: 'fake',
  runtime_options: {},
  runtime_ref: null,
  agent_cli: 'claude',
  model: null,
  thinking: null,
  effort: null,
  model_inherited: false,
  thinking_inherited: false,
  unrestricted: false,
  options: { wake_interval_s: 0, wake_prompt: '', wake_for_bridges: false, autocompact: { enabled: false, threshold: 0.8 }, coordinator: false, manager: false, cross_project: false, rank: null, spawns: null, plan_mode: false },
  capabilities: [],
  skills: [],
  bridge_targets: [],
  state: 'idle',
  session_id: null,
  session_cli: null,
  error: null,
};

describe('Shell', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        const url = typeof req === 'string' ? req : req.url;
        const body = url.includes('/api/runtimes')
          ? [{ name: 'fake', label: 'Fake', isolated: false, options_schema: { type: 'object' }, available: true, detail: '', default: true }]
          : { nodes: [agent], edges: [], channels: [], ports: [], levels: { a1: 0 } };
        return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
    useDashboard.setState({ nodes: { a1: agent }, selectedId: null, area: null, view: null, createAgent: { open: false, defaults: {} } });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows registered tabs, actions, views and dialog sections', async () => {
    registerInspectorTab({ id: 'test-tab', title: 'Test tab', kinds: ['agent'], component: ({ node }) => <p>tab for {node.name}</p> });
    registerView({ id: 'test-view', title: 'Test view', placement: 'drawer', component: () => <p>view body</p> });
    registerNodeAction({ id: 'test-action', label: 'Do it', kinds: ['agent'], run: (n, ctx) => ctx.openView('test-view', { agent: n.id }) });
    registerCreateAgentSection({ id: 'test-section', title: 'Extra', component: () => <p>extra section</p> });

    render(<Shell />);
    expect(screen.getByText('Select a node to inspect it.')).toBeTruthy();
    act(() => useDashboard.getState().select('a1'));
    fireEvent.click(screen.getByRole('tab', { name: 'Test tab' }));
    expect(screen.getByText('tab for worker')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Do it' }));
    expect(await screen.findByText('view body')).toBeTruthy();
    expect(useDashboard.getState().view).toEqual({ id: 'test-view', params: { agent: 'a1' } });

    await act(async () => useDashboard.getState().loadRuntimes());
    act(() => useDashboard.getState().openCreateAgent());
    expect(screen.getByText('extra section')).toBeTruthy();
  });

  it('marks the active area in the switch; tools open over the area and return to it', () => {
    registerView({ id: 'test-area', title: 'Board', placement: 'fullscreen', zone: 'area', component: () => <p>area body</p> });
    registerView({ id: 'test-tool', title: 'Inbox', placement: 'drawer', component: ({ close }) => <button onClick={close}>done here</button> });
    registerView({ id: 'test-end', title: 'Everything settings', placement: 'drawer', zone: 'end', icon: () => <svg />, component: () => <p>settings body</p> });
    render(<Shell />);
    const areas = screen.getByRole('navigation', { name: 'areas' });
    const current = () => within(areas).getAllByRole('button').filter((b) => b.getAttribute('aria-current') === 'page').map((b) => b.textContent);
    expect(current()).toEqual(['Canvas']);
    // Areas are not tools, and the dashboard-wide view is an icon button at the end.
    expect(within(screen.getByRole('navigation', { name: 'tools' })).queryByRole('button', { name: 'Board' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Everything settings' }).getAttribute('title')).toBe('Everything settings');

    fireEvent.click(within(areas).getByRole('button', { name: 'Board' }));
    expect(current()).toEqual(['Board']);
    expect(screen.getByText('area body')).toBeTruthy();

    // A tool opened from the area keeps it; closing the tool lands on the area again.
    fireEvent.click(screen.getByRole('button', { name: 'Inbox' }));
    expect(screen.getByRole('button', { name: 'done here' })).toBeTruthy();
    expect(useDashboard.getState().area?.id).toBe('test-area');
    fireEvent.click(screen.getByRole('button', { name: 'done here' }));
    expect(useDashboard.getState().view).toBeNull();
    expect(current()).toEqual(['Board']);
    expect(screen.getByText('area body')).toBeTruthy();

    // The tool's own close button and closeView() do the same; a second closeView() leaves the area.
    act(() => useDashboard.getState().openView('test-tool'));
    fireEvent.click(within(screen.getAllByRole('complementary', { name: 'drawer' })[1]).getByRole('button', { name: 'Close' }));
    expect(current()).toEqual(['Board']);
    act(() => useDashboard.getState().closeView());
    expect(current()).toEqual(['Canvas']);

    // openView of an area keeps its params; switching the area closes an open tool.
    act(() => useDashboard.getState().openView('test-area', { task: 't1' }));
    expect(useDashboard.getState().area).toEqual({ id: 'test-area', params: { task: 't1' } });
    act(() => useDashboard.getState().openView('test-tool'));
    fireEvent.click(within(areas).getByRole('button', { name: 'Canvas' }));
    expect(useDashboard.getState().view).toBeNull();
    expect(screen.queryByText('area body')).toBeNull();
    expect(current()).toEqual(['Canvas']);

    // The area's close button goes back to the canvas.
    fireEvent.click(within(areas).getByRole('button', { name: 'Board' }));
    fireEvent.click(screen.getByRole('button', { name: 'Back to canvas' }));
    expect(current()).toEqual(['Canvas']);
  });
});
