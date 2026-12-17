import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode, Channel, Edge, GraphNode, GroupNode } from '../../api/types';
import { registerNodeFoldout } from '../../app/registry';
import { useDashboard } from '../../app/store';
import { Canvas } from './Canvas';
import { useCanvas } from './canvasStore';
import { useClipboard } from './clipboard';

class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const base = {
  kind: 'agent',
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
};
const orch = {
  ...base,
  id: 'o',
  name: 'Orchestrator',
  preset: 'orchestrator',
} as AgentNode;
const worker = {
  ...base,
  id: 'w',
  name: 'Worker',
  position: { x: 400, y: 0 },
} as AgentNode;
const team = {
  id: 'g',
  kind: 'group',
  project: 'p1',
  name: 'Team',
  parent: null,
  position: { x: 0, y: 300 },
  skills: [],
  agent_cli: null,
  model: null,
  thinking: null,
} as GroupNode;
const inner = {
  ...base,
  id: 'i',
  name: 'Inner',
  parent: 'g',
  state: 'working',
} as AgentNode;
const inner2 = {
  ...base,
  id: 'j',
  name: 'Inner2',
  parent: 'g',
  position: { x: 300, y: 0 },
} as AgentNode;
const channels: Record<string, Channel> = {
  c: { id: 'c', name: 'A', kind: 'static', open: true, opened_by: null, expires_at: null, project: 'p1', peer_project: null, options: { direction: 'both', files: true, max_file_mb: 20, paused: false } },
};
const edges: Record<string, Edge> = {
  e: { id: 'e', channel: 'c', scope: null, a: { node: 'o' }, b: { node: 'g' } },
};

describe('Canvas', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', RO);
    // jsdom has no DOMMatrix; React Flow reads the zoom from it when nodes report their size.
    vi.stubGlobal(
      'DOMMatrixReadOnly',
      class {
        m22 = 1;
      },
    );
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('[]', { status: 404 })),
    );
    const nodes: Record<string, GraphNode> = {
      o: orch,
      w: worker,
      g: team,
      i: inner,
      j: inner2,
    };
    useDashboard.setState({
      nodes,
      edges,
      channels,
      selectedId: null,
      view: null,
    });
    localStorage.clear();
    useCanvas.setState({
      expanded: new Set(),
      scope: null,
      foldouts: {},
      selectedEdge: null,
      dropTarget: null,
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('expands a group in place on click, keeps the level around it, and collapses with Escape', async () => {
    render(<Canvas />);
    expect(screen.getByText('Orchestrator')).toBeTruthy();
    expect(screen.getByText('Orchestrator · hub')).toBeTruthy();
    expect(screen.getByText('Worker')).toBeTruthy();
    // Inside the group only as a member chip of the group card, not as a card of its own.
    const cardNames = () => [...document.querySelectorAll('.ad-node__name')].map((el) => el.textContent);
    expect(cardNames()).not.toContain('Inner');

    await act(async () => {
      fireEvent.click(screen.getByText('Team'));
    });
    // A click on the name expands after the double-click delay (a double-click renames).
    await waitFor(() => expect(useCanvas.getState().expanded.has('g')).toBe(true));
    expect(useDashboard.getState().selectedId).toBe('g');
    // The top level stays, the members join it inside the frame, the port is on its border.
    expect(cardNames()).toEqual(['Orchestrator', 'Worker', 'Inner', 'Inner2']);
    expect(document.querySelector('.ad-frame')).toBeTruthy();
    expect(screen.getByText('no receiver')).toBeTruthy();
    expect(screen.getByRole('navigation', { name: 'Group path' }).textContent).toContain('Team');
    // Remembered across reloads.
    expect(JSON.parse(localStorage.getItem('agentDashboard.canvas.expanded')!)).toEqual({ default: ['g'] });

    // Escape collapses the innermost open group holding the selection.
    await act(async () => {
      useDashboard.getState().select('i');
    });
    await act(async () => {
      fireEvent.keyDown(window, { key: 'Escape' });
    });
    expect(useCanvas.getState().expanded.has('g')).toBe(false);
    expect(useDashboard.getState().selectedId).toBe('g');
    expect(cardNames()).not.toContain('Inner');
    // Enter on the selected group opens it again; the collapse button closes it.
    await act(async () => {
      fireEvent.keyDown(window, { key: 'Enter' });
    });
    expect(cardNames()).toContain('Inner');
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Collapse Team' }));
    });
    expect(cardNames()).not.toContain('Inner');
  });

  it('marks managers and coordinators differently', () => {
    const nodes: Record<string, GraphNode> = {
      m: { ...worker, id: 'm', name: 'Boss', options: { ...worker.options, manager: true } },
      c: { ...worker, id: 'c', name: 'Coord', position: { x: 0, y: 300 }, options: { ...worker.options, coordinator: true } },
      p: { ...worker, id: 'p', name: 'Plain', position: { x: 0, y: 600 } },
    };
    useDashboard.setState({ nodes, edges: {}, channels: {} });
    render(<Canvas />);
    const roles = [...document.querySelectorAll('.ad-node__role')].map((el) => el.getAttribute('data-role'));
    expect(roles.sort()).toEqual(['coordinator', 'manager']);
    expect(screen.getByText('manager')).toBeTruthy();
    expect(screen.getByText('coordinator')).toBeTruthy();
  });

  it('renders registered fold-outs as collapsible sections', async () => {
    const off = registerNodeFoldout({
      id: 'bridge-test',
      title: 'Bridge',
      kinds: ['agent'],
      component: ({ node }) => <p>bridge of {node.name}</p>,
    });
    render(<Canvas />);
    const toggles = screen.getAllByText('Bridge');
    expect(screen.queryByText('bridge of Worker')).toBeNull();
    await act(async () => {
      fireEvent.click(toggles[1]);
    });
    expect(screen.getByText(/bridge of (Worker|Orchestrator)/)).toBeTruthy();
    off();
  });
  it('copies with Ctrl+C and pastes with Ctrl+V, but leaves the keys alone while typing', async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        calls.push({ url: request.url, body: request.method === 'POST' ? await request.clone().json() : null });
        return new Response(JSON.stringify({ nodes: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }),
    );
    useClipboard.getState().set(null);
    render(<Canvas />);
    await act(async () => {
      useDashboard.getState().select('w');
    });

    // Focus in an input: the keys belong to the input.
    const input = document.createElement('input');
    document.body.appendChild(input);
    input.focus();
    await act(async () => {
      fireEvent.keyDown(input, { key: 'c', ctrlKey: true });
    });
    expect(useClipboard.getState().clip).toBeNull();
    input.remove();

    await act(async () => {
      fireEvent.keyDown(window, { key: 'c', ctrlKey: true });
    });
    expect(useClipboard.getState().clip).toMatchObject({ mode: 'copy', nodes: ['w'] });
    await act(async () => {
      fireEvent.keyDown(window, { key: 'v', metaKey: true });
    });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/nodes/paste'))).toBe(true));
    const paste = calls.find((c) => c.url.endsWith('/api/nodes/paste'))!;
    expect(paste.body).toMatchObject({ nodes: ['w'], mode: 'copy', parent: null, position: null });
  });
});
