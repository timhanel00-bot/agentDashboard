import { act, fireEvent, render, screen } from '@testing-library/react';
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
  effort: null,
  unrestricted: false,
  options: { wake_interval_s: 0, wake_prompt: '', autocompact: { enabled: false, threshold: 0.8 }, coordinator: false, manager: false, cross_project: false, rank: null, spawns: null },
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
    useDashboard.setState({ nodes: { a1: agent }, selectedId: null, view: null });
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
});
