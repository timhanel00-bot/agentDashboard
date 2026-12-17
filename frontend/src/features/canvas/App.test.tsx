import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode } from '../../api/types';
import '../../app/core';
import { Shell } from '../../app/Shell';
import { useDashboard } from '../../app/store';
import '../attention';
import '../inspector';
import '../palette';
import { useAttention } from '../attention/store';
import './index';

class FakeSocket {
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  close() {}
}
class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const worker = {
  id: 'w',
  kind: 'agent',
  name: 'Worker',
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
  options: {
    wake_interval_s: 0,
    wake_prompt: '', wake_for_bridges: false,
    autocompact: { enabled: false, threshold: 0.8 },
    coordinator: false,
    manager: false,
    cross_project: false, rank: null, spawns: null, plan_mode: false,
  },
  capabilities: [],
  skills: [],
  bridge_targets: [],
  state: 'idle',
  session_id: null,
  session_cli: null,
  error: null,
} as AgentNode;

describe('app with the WP-A features', () => {
  let requests: Request[] = [];
  beforeEach(() => {
    requests = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('ResizeObserver', RO);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        requests.push(req);
        const path = new URL(req.url).pathname;
        if (path === '/api/network')
          return Response.json({
            nodes: [worker],
            edges: [],
            channels: [],
            ports: [],
            levels: { w: 0 },
          });
        if (path === '/api/runtimes') return Response.json([]);
        if (path === '/api/attention')
          return Response.json([
            {
              id: 'i',
              agent: 'w',
              kind: 'blocker',
              summary: 'stuck',
              created_at: '2026-01-01T00:00:00Z',
              resolved_at: null,
            },
          ]);
        if (path === '/api/nodes/w' && req.method === 'PATCH') return Response.json({ ...worker, name: 'Renamed' });
        return new Response('{"detail":"Not Found"}', { status: 404 });
      }),
    );
    useDashboard.setState({
      nodes: { w: worker },
      edges: {},
      channels: {},
      selectedId: null,
      view: null,
      connection: 'closed',
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders palette, canvas, attention badge, settings and delete confirmation', async () => {
    render(<Shell />);
    expect(screen.getByText('Blank agent')).toBeTruthy();
    expect(document.querySelector('.ad-node__name')?.textContent).toBe('Worker');

    // Attention: the header badge counts open items once the stream is open.
    await act(async () => {
      useDashboard.setState({ connection: 'open' });
      await useAttention.getState().load();
    });
    expect(screen.getByLabelText('1 open')).toBeTruthy();
    expect(document.querySelector('.ad-node__attention')?.textContent).toBe('1');

    // Inspector settings save a PATCH with only the changed field.
    act(() => useDashboard.getState().select('w'));
    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'Renamed' },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    });
    const patch = requests.find((r) => r.method === 'PATCH')!;
    expect(await patch.clone().json()).toEqual({ name: 'Renamed' });

    // Delete asks in the app dialog; Escape cancels without a request.
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByRole('alertdialog')).toBeTruthy();
    await act(async () => {
      fireEvent.keyDown(window, { key: 'Escape' });
    });
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(requests.some((r) => r.method === 'DELETE')).toBe(false);
  });
});
