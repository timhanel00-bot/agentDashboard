import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentNode, RuntimeInfo } from '../api/types';
import { Inspector } from './Inspector';
import { useDashboard } from './store';
import { useVault, type VaultStatus } from './vault';

// PLAN.md 11.3: terok has no per-agent option any more; the project binding replaces it.
const terok: RuntimeInfo = {
  name: 'terok',
  label: 'terok',
  isolated: true,
  available: true,
  detail: '',
  default: true,
  options_schema: { type: 'object', properties: {} },
};

const orchestrator = {
  id: 'o1',
  kind: 'agent',
  name: 'Orchestrator',
  parent: null,
  position: { x: 0, y: 0 },
  preset: 'orchestrator',
  project: 'p1',
  preset_applied: true,
  role_instructions: '',
  runtime: 'terok',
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
  state: 'created',
  session_id: null,
  session_cli: null,
  error: null,
} as AgentNode;

describe('start problems', () => {
  afterEach(() => useDashboard.setState({ nodes: {}, selectedId: null, runtimes: [] }));

  it('never asks for a terok project, and shows a failed start at the top of the inspector', () => {
    useDashboard.setState({ nodes: { o1: orchestrator }, selectedId: 'o1', runtimes: [terok] });
    const { rerender } = render(<Inspector />);
    expect(document.body.textContent).not.toContain('terok project');
    expect(screen.queryByRole('status')).toBeNull();
    const failed = { ...orchestrator, state: 'error', error: 'start failed: vault locked' } as AgentNode;
    useDashboard.setState({ nodes: { o1: failed } });
    rerender(<Inspector />);
    expect(screen.getByRole('alert').textContent).toBe('start failed: vault locked');
  });

  it('offers Unlock vault on a locked-vault failure, then Start again once terok reports it open', async () => {
    const requests: string[] = [];
    const locked: VaultStatus = { state: 'locked', detail: '', command: 'terok vault unlock', waiting: true, checked_at: null, cleared: [] };
    vi.stubGlobal(
      'fetch',
      vi.fn(async (req: Request) => {
        requests.push(`${req.method} ${new URL(req.url).pathname}`);
        return new Response(JSON.stringify(locked), { status: 200, headers: { 'content-type': 'application/json' } });
      }),
    );
    const error = "start failed: terok's credential vault is locked, so no task can start. Run `terok vault unlock` in a terminal";
    useDashboard.setState({ nodes: { o1: { ...orchestrator, state: 'error', error } as AgentNode }, selectedId: 'o1', runtimes: [terok] });
    const { rerender } = render(<Inspector />);
    fireEvent.click(screen.getByRole('button', { name: /Unlock vault/ }));
    await waitFor(() => expect(requests).toEqual(['POST /api/runtimes/terok/vault/unlock']));
    expect(await screen.findByRole('button', { name: /Waiting for the terminal/ })).toBeTruthy();
    // terok.vault: unlocked, the backend cleared the failure; nothing starts by itself.
    act(() => {
      useVault.getState().apply({ ...locked, state: 'unlocked', waiting: false, cleared: ['o1'] });
      useDashboard.setState({ nodes: { o1: { ...orchestrator, state: 'stopped' } as AgentNode } });
    });
    rerender(<Inspector />);
    expect(screen.queryByRole('button', { name: /Unlock vault/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Start again' })).toBeTruthy();
    expect(requests).toEqual(['POST /api/runtimes/terok/vault/unlock']);
    vi.unstubAllGlobals();
    useVault.setState({ status: null, cleared: {} });
  });
});
